"""
Interpretación de cada marcación según el cálculo de asistencia, no según la etiqueta
(Entrada/Salida) que envía el biométrico. El motor ordena las marcaciones por hora: la primera
es la entrada, la última la salida y, con 4 o más, la 2.ª y 3.ª son salida y regreso de almuerzo.
"""
from datetime import timedelta
from typing import Dict, Iterable, List

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.models.attendance_raw import AttendanceRaw
from app.models.attendance_record import AttendanceProcessed
from app.models.employee import Employee

ROLE_LABELS = {
    "entry": "Entrada",
    "break_out": "Salida almuerzo",
    "break_in": "Regreso almuerzo",
    "exit": "Salida",
    "duplicate": "Duplicada (toque repetido)",
    "intermediate": "Intermedia",
    "outside": "Fuera de jornada",
    "pending": "Sin calcular",
}

DEVICE_STATE_LABELS = {0: "Entrada", 1: "Salida", 2: "Salida break", 3: "Entrada break", 4: "Entrada extra", 5: "Salida extra"}
DUPLICATE_SECONDS = 180


def interpret_punches(db: Session, punches: Iterable[AttendanceRaw]) -> Dict[int, str]:
    """Devuelve {id de marcación: rol interpretado} para las marcaciones dadas."""
    punches = list(punches)
    if not punches:
        return {}

    pin_to_emp = {}
    pins = {p.user_pin for p in punches if not p.employee_id}
    if pins:
        pin_to_emp = {e.biometric_pin: e.id for e in db.query(Employee.id, Employee.biometric_pin)
                      .filter(Employee.biometric_pin.in_(list(pins))).all()}

    def emp_of(p: AttendanceRaw):
        return p.employee_id or pin_to_emp.get(p.user_pin)

    emp_ids = {emp_of(p) for p in punches} - {None}
    if not emp_ids:
        return {p.id: "pending" for p in punches}

    d_min = min(p.timestamp for p in punches).date() - timedelta(days=1)
    d_max = max(p.timestamp for p in punches).date()
    records: List[AttendanceProcessed] = db.query(AttendanceProcessed).filter(
        AttendanceProcessed.employee_id.in_(list(emp_ids)),
        AttendanceProcessed.date >= d_min,
        AttendanceProcessed.date <= d_max
    ).all()

    # Marcaciones usadas por el cálculo: (empleado, fecha y hora) -> rol
    used: Dict[tuple, str] = {}
    spans: Dict[int, list] = {}
    for r in records:
        for field, role in (("first_check_in", "entry"), ("break_out", "break_out"),
                            ("break_in", "break_in"), ("last_check_out", "exit")):
            ts = getattr(r, field)
            if ts:
                used[(r.employee_id, ts.replace(microsecond=0))] = role
        if r.first_check_in:
            spans.setdefault(r.employee_id, []).append(
                (r.first_check_in, r.last_check_out or r.first_check_in, r.status))

    result: Dict[int, str] = {}
    for p in punches:
        emp = emp_of(p)
        ts = p.timestamp.replace(microsecond=0)
        role = used.get((emp, ts))
        if role:
            result[p.id] = role
            continue
        near_used = any(abs((ts - k[1]).total_seconds()) <= DUPLICATE_SECONDS for k in used if k[0] == emp)
        if near_used:
            result[p.id] = "duplicate"
            continue
        inside = any(start <= ts <= end for start, end, _ in spans.get(emp, []))
        if inside:
            result[p.id] = "intermediate"
        elif any(r.employee_id == emp and r.date in (ts.date(), ts.date() - timedelta(days=1)) for r in records):
            result[p.id] = "outside"
        else:
            result[p.id] = "pending"
    return result
