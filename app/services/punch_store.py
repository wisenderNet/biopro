"""
Almacenamiento único de marcaciones crudas para todas las fuentes (ADMS, Pull TCP, BioAccess,
archivos USB/Excel). Garantiza la misma deduplicación en todas: una marcación se identifica por
(PIN, fecha y hora al segundo). Así, la misma marcación recibida por ADMS y por BioAccess no se
duplica aunque cada fuente informe distinto el tipo de marcación.
"""
import logging
from dataclasses import dataclass, field
from datetime import datetime, date
from typing import Dict, Iterable, List, Optional, Set, Tuple

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.attendance_raw import AttendanceRaw
from app.models.employee import Employee

logger = logging.getLogger(__name__)


@dataclass
class PunchInput:
    user_pin: str
    timestamp: datetime
    punch_state: int = 0
    verify_type: int = 15
    source: str = "pull_zkteco"
    device_id: Optional[int] = None
    raw_line: Optional[str] = None
    work_code: str = "0"


@dataclass
class StoreResult:
    inserted: int = 0
    duplicated: int = 0
    pins_dates: Dict[str, Set[date]] = field(default_factory=dict)


def _key(pin: str, ts: datetime) -> Tuple[str, str]:
    return (pin, ts.replace(microsecond=0).strftime("%Y-%m-%d %H:%M:%S"))


def employee_pin_map(db: Session) -> Dict[str, int]:
    """PIN -> id de empleado (activos e inactivos: la marcación queda vinculada igual)."""
    return {e.biometric_pin: e.id for e in db.query(Employee.id, Employee.biometric_pin).all()}


def store_punches(db: Session, punches: Iterable[PunchInput], sync_history_id: Optional[int] = None,
                  pin_map: Optional[Dict[str, int]] = None) -> StoreResult:
    items: List[PunchInput] = []
    for p in punches:
        pin = str(p.user_pin or "").strip()
        if not pin or not p.timestamp:
            continue
        p.user_pin = pin[:50]
        p.timestamp = p.timestamp.replace(microsecond=0, tzinfo=None)
        items.append(p)

    result = StoreResult()
    if not items:
        return result

    pin_map = pin_map if pin_map is not None else employee_pin_map(db)
    pins = {p.user_pin for p in items}
    min_ts = min(p.timestamp for p in items)
    max_ts = max(p.timestamp for p in items)

    existing: Set[Tuple[str, str]] = set()
    pin_list = list(pins)
    for i in range(0, len(pin_list), 500):
        chunk = pin_list[i:i + 500]
        for pin, ts in db.query(AttendanceRaw.user_pin, AttendanceRaw.timestamp).filter(
            AttendanceRaw.user_pin.in_(chunk),
            AttendanceRaw.timestamp >= min_ts,
            AttendanceRaw.timestamp <= max_ts
        ).all():
            existing.add(_key(pin, ts))

    new_rows: List[AttendanceRaw] = []
    for p in items:
        k = _key(p.user_pin, p.timestamp)
        if k in existing:
            result.duplicated += 1
            continue
        existing.add(k)
        new_rows.append(AttendanceRaw(
            device_id=p.device_id,
            user_pin=p.user_pin,
            employee_id=pin_map.get(p.user_pin),
            timestamp=p.timestamp,
            punch_state=int(p.punch_state or 0),
            verify_type=int(p.verify_type if p.verify_type is not None else 15),
            work_code=(p.work_code or "0")[:20],
            source=p.source,
            raw_line=(p.raw_line or "")[:2000] or None,
            sync_history_id=sync_history_id,
        ))

    if not new_rows:
        return result

    # Inserción en bloque; si otra fuente insertó lo mismo en paralelo, se reintenta fila por fila.
    try:
        with db.begin_nested():
            db.add_all(new_rows)
            db.flush()
        inserted_rows = new_rows
    except IntegrityError:
        inserted_rows = []
        for row in new_rows:
            fresh = AttendanceRaw(**{c: getattr(row, c) for c in (
                "device_id", "user_pin", "employee_id", "timestamp", "punch_state", "verify_type",
                "work_code", "source", "raw_line", "sync_history_id")})
            try:
                with db.begin_nested():
                    db.add(fresh)
                    db.flush()
                inserted_rows.append(fresh)
            except IntegrityError:
                result.duplicated += 1

    for row in inserted_rows:
        result.inserted += 1
        result.pins_dates.setdefault(row.user_pin, set()).add(row.timestamp.date())
    return result
