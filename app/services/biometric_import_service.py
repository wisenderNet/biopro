import logging
from datetime import datetime, date, timedelta
from typing import Dict, Any, Optional, List

import psycopg2
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.models.employee import Employee
from app.models.department import Department
from app.models.device import Device
from app.models.sync_history import SyncHistory
from app.models.system_setting import SystemSetting
from app.services.attendance_engine import AttendanceCalculationEngine
from app.services.punch_store import PunchInput, store_punches, employee_pin_map
from app.utils import get_ecuador_now

logger = logging.getLogger(__name__)

# Marcaciones que llegan tarde al repositorio (equipo sin red que descarga su buffer) se
# recuperan releyendo esta ventana hacia atrás en cada ciclo. La deduplicación evita repetidos.
LOOKBACK = timedelta(days=3)
CURSOR_KEY = "bioaccess_last_import_event_time"


def _get_cursor(db: Session) -> Optional[datetime]:
    row = db.query(SystemSetting).filter(SystemSetting.key == CURSOR_KEY).first()
    if row and row.value:
        try:
            return datetime.fromisoformat(row.value)
        except ValueError:
            return None
    return None


def _set_cursor(db: Session, value: datetime) -> None:
    row = db.query(SystemSetting).filter(SystemSetting.key == CURSOR_KEY).first()
    if not row:
        row = SystemSetting(key=CURSOR_KEY, description="Última fecha de evento importada desde BioAccess")
        db.add(row)
    row.value = value.replace(microsecond=0).isoformat()


def _unique_employee_code(db: Session, pin_str: str) -> str:
    base = f"EMP-{pin_str.zfill(4)}" if pin_str.isdigit() else f"EMP-{pin_str}"
    base = base[:45]
    code, n = base, 1
    while db.query(Employee.id).filter(Employee.employee_code == code).first():
        n += 1
        code = f"{base}-{n}"
    return code


class BiometricImportService:
    @staticmethod
    def _connect():
        try:
            return psycopg2.connect(
                host=settings.BIOACCESS_DB_HOST,
                port=settings.BIOACCESS_DB_PORT,
                dbname=settings.BIOACCESS_DB_NAME,
                user=settings.BIOACCESS_DB_USER,
                password=settings.BIOACCESS_DB_PASSWORD,
                connect_timeout=settings.BIOACCESS_DB_CONNECT_TIMEOUT
            )
        except Exception as e:
            logger.error(f"No se pudo conectar a la base de BioAccess en {settings.BIOACCESS_DB_PORT}: {e}")
            raise RuntimeError(f"Error de conexión con el repositorio del biométrico: {str(e)}")

    @staticmethod
    def _fetch(conn, sql: str, params=None) -> List[tuple]:
        cur = conn.cursor()
        try:
            cur.execute(sql, params or ())
            return cur.fetchall()
        except Exception:
            conn.rollback()
            raise
        finally:
            cur.close()

    @classmethod
    def _sync_departments(cls, db: Session, conn) -> Dict[str, int]:
        dept_map: Dict[str, int] = {}
        for b_id, b_code, b_name in cls._fetch(conn, "SELECT id, code, name FROM auth_department ORDER BY id ASC;"):
            d_name = (b_name or f"Departamento {b_code}").strip()[:100]
            d_code = (b_code or f"DEP-{b_id}").strip()[:20]
            dept = db.query(Department).filter((Department.code == d_code) | (Department.name == d_name)).first()
            if not dept:
                dept = Department(code=d_code, name=d_name)
                db.add(dept)
                db.flush()
            dept_map[str(b_id)] = dept.id
        return dept_map

    @classmethod
    def _sync_employees(cls, db: Session, conn, dept_map: Dict[str, int]) -> Dict[str, Any]:
        templates: Dict[str, Dict[str, bool]] = {}
        try:
            for p_pin, b_type in cls._fetch(conn, "SELECT person_pin, bio_type FROM pers_biotemplate WHERE bio_type IN (1, 9);"):
                t = templates.setdefault(str(p_pin).strip(), {"has_fingerprint": False, "has_face": False})
                if b_type == 1:
                    t["has_fingerprint"] = True
                elif b_type == 9:
                    t["has_face"] = True
        except Exception as e:
            logger.warning(f"Aviso al consultar pers_biotemplate: {e}")

        rows = cls._fetch(conn, """
            SELECT id, pin, name, last_name, auth_dept_id, id_card, mobile_phone, email, gender, hire_date, status, update_time
            FROM pers_person ORDER BY id ASC;
        """)

        existing = {e.biometric_pin: e for e in db.query(Employee).all()}
        created = updated = 0
        errors: List[str] = []

        for row in rows:
            (_b_id, pin, name, last_name, auth_dept_id, id_card, phone, email, _gender, hire_date, status, bio_update_time) = row
            pin_str = str(pin or "").strip()
            if not pin_str:
                continue
            first_name = (name or "").strip()[:100]
            surname = (last_name or "").strip()[:100]
            dept_id = dept_map.get(str(auth_dept_id))
            is_active = (status == 0)
            bio = templates.get(pin_str, {"has_fingerprint": False, "has_face": False})
            bio_update_utc = (bio_update_time + timedelta(hours=5)) if bio_update_time else None
            doc = (id_card or "").strip()[:50] or None

            try:
                with db.begin_nested():
                    emp = existing.get(pin_str)
                    if doc:
                        owner = db.query(Employee.id).filter(Employee.document_id == doc).first()
                        if owner and (emp is None or owner[0] != emp.id):
                            errors.append(f"PIN {pin_str}: la cédula {doc} ya pertenece a otro empleado; no se asignó.")
                            doc = None
                    if not emp:
                        emp = Employee(
                            employee_code=_unique_employee_code(db, pin_str),
                            biometric_pin=pin_str,
                            first_name=first_name or "Empleado",
                            last_name=surname or pin_str,
                            document_id=doc,
                            department_id=dept_id,
                            phone=(phone or "").strip()[:50] or None,
                            email=(email or "").strip()[:100] or None,
                            hire_date=hire_date,
                            is_active=is_active,
                            has_fingerprint=bio["has_fingerprint"],
                            has_face=bio["has_face"]
                        )
                        db.add(emp)
                        db.flush()
                        existing[pin_str] = emp
                        created += 1
                    elif not emp.is_active and emp.deactivated_at is not None:
                        # Dado de baja en BioControl: BioAccess no lo reactiva ni le cambia el nombre
                        # ("BAJA - ..."). Si el equipo le reasignó el PIN a otra persona, sus marcaciones
                        # quedan retenidas para revisión (Empleados > Revisión de bajas).
                        emp.has_fingerprint = bio["has_fingerprint"]
                        emp.has_face = bio["has_face"]
                        db.flush()
                    else:
                        # No sobrescribir ediciones locales más recientes hechas en BioControl
                        bio_is_newer = emp.updated_at is None or (
                            bio_update_utc is not None and bio_update_utc > emp.updated_at + timedelta(seconds=2))
                        if first_name and first_name != "Empleado" and bio_is_newer:
                            emp.first_name = first_name
                        if surname and surname != pin_str and bio_is_newer:
                            emp.last_name = surname
                        if dept_id and (emp.department_id is None or bio_is_newer):
                            emp.department_id = dept_id
                        if doc and not emp.document_id:
                            emp.document_id = doc
                        if phone and not emp.phone:
                            emp.phone = phone.strip()[:50]
                        if email and not emp.email:
                            emp.email = email.strip()[:100]
                        if bio_is_newer:
                            emp.is_active = is_active
                        emp.has_fingerprint = bio["has_fingerprint"]
                        emp.has_face = bio["has_face"]
                        db.flush()
                        updated += 1
            except IntegrityError as e:
                errors.append(f"PIN {pin_str}: no se pudo sincronizar ({e.orig.__class__.__name__}).")
                logger.warning(f"Empleado PIN {pin_str} omitido en sincronización BioAccess: {e.orig}")

        return {"created": created, "updated": updated, "total": len(existing), "errors": errors}

    @classmethod
    def _fetch_transactions(cls, conn, since: Optional[datetime]) -> List[PunchInput]:
        punches: List[PunchInput] = []
        where = "WHERE att_datetime >= %s" if since else ""
        try:
            for pin, att_dt, state, verify in cls._fetch(conn, f"""
                SELECT pers_person_pin, att_datetime, att_state, att_verify
                FROM att_transaction {where} ORDER BY att_datetime ASC;
            """, (since,) if since else None):
                if pin and att_dt:
                    punches.append(PunchInput(
                        user_pin=str(pin).strip(), timestamp=att_dt,
                        punch_state=int(state) if str(state or "").isdigit() else 0,
                        verify_type=int(verify) if str(verify or "").isdigit() else 15,
                        source="biometric_sync", raw_line=f"BIO_SYNC|PIN:{pin}|TIME:{att_dt}|STATE:{state}"
                    ))
        except Exception as e:
            logger.warning(f"Aviso al leer att_transaction: {e}")

        if not settings.BIOACCESS_IMPORT_ACC_TRANSACTION:
            return punches

        valid_events = [int(x) for x in (settings.BIOACCESS_ACC_VALID_EVENTS or "").split(",") if x.strip().isdigit()]
        time_filter = "event_time >= %s" if since else "1=1"
        params: list = [since] if since else []
        rows = None
        if valid_events:
            try:
                rows = cls._fetch(conn, f"""
                    SELECT pin, event_time, event_point_name, verify_mode_no
                    FROM acc_transaction
                    WHERE {time_filter} AND pin IS NOT NULL AND pin <> '' AND event_no = ANY(%s)
                    ORDER BY event_time ASC;
                """, tuple(params + [valid_events]))
            except Exception as e:
                logger.warning(f"acc_transaction sin columna event_no utilizable ({e}); se omite para no importar accesos denegados.")
                rows = []
        else:
            try:
                rows = cls._fetch(conn, f"""
                    SELECT pin, event_time, event_point_name, verify_mode_no
                    FROM acc_transaction WHERE {time_filter} AND pin IS NOT NULL AND pin <> ''
                    ORDER BY event_time ASC;
                """, tuple(params))
            except Exception as e:
                logger.warning(f"Aviso al leer acc_transaction: {e}")
                rows = []

        for pin, event_dt, point_name, verify in rows or []:
            if pin and event_dt:
                punches.append(PunchInput(
                    user_pin=str(pin).strip(), timestamp=event_dt, punch_state=0,
                    verify_type=int(verify) if str(verify or "").isdigit() else 15,
                    source="biometric_sync", raw_line=f"ACC_SYNC|PIN:{pin}|TIME:{event_dt}|POINT:{point_name}"
                ))
        return punches

    @classmethod
    def sync_from_biometric(cls, db: Session, sync_history_id: Optional[int] = None) -> Dict[str, Any]:
        """
        Sincroniza departamentos, empleados y marcaciones desde el repositorio BioAccess.
        Las marcaciones se leen desde el último evento importado menos 3 días, de modo que los
        registros que un equipo sube con retraso también se incorporan.
        """
        conn = cls._connect()
        try:
            dept_map = cls._sync_departments(db, conn)
            emp_result = cls._sync_employees(db, conn, dept_map)
            db.commit()

            cursor = _get_cursor(db)
            since = (cursor - LOOKBACK) if cursor else None
            punches = cls._fetch_transactions(conn, since)
        finally:
            try:
                conn.close()
            except Exception:
                pass

        device = db.query(Device).filter(Device.connection_type == "adms", Device.is_enabled == True) \
            .order_by(Device.id.asc()).first() or db.query(Device).order_by(Device.id.asc()).first()

        history = db.query(SyncHistory).filter(SyncHistory.id == sync_history_id).first() if sync_history_id else None
        if not history:
            history = SyncHistory(device_id=device.id if device else None, started_at=get_ecuador_now(),
                                  sync_type="bio_import", status="running")
            db.add(history)
            db.flush()

        for p in punches:
            p.device_id = device.id if device else None
        res = store_punches(db, punches, sync_history_id=history.id, pin_map=employee_pin_map(db))

        if punches:
            newest = max(p.timestamp for p in punches)
            if cursor is None or newest > cursor:
                _set_cursor(db, newest)

        if device:
            device.user_count = emp_result["total"]
            device.record_count = (device.record_count or 0) + res.inserted
            device.status = "online"
            device.last_sync_at = get_ecuador_now()
            device.last_error = None

        history.finished_at = get_ecuador_now()
        history.records_fetched = len(punches)
        history.records_inserted = res.inserted
        history.records_duplicated = res.duplicated
        history.status = "partial" if emp_result["errors"] else "success"
        if emp_result["errors"]:
            history.error_message = "; ".join(emp_result["errors"][:20])
        db.commit()

        # Recalcular solo lo afectado + ayer y hoy para todos (ausencias y jornadas nocturnas)
        try:
            AttendanceCalculationEngine.calculate_for_punches(db, res.pins_dates)
            today = date.today()
            AttendanceCalculationEngine.calculate_range(db, today - timedelta(days=1), today)
        except Exception as e:
            logger.warning(f"Aviso en cálculo de asistencia tras sincronización: {e}")

        return {
            "status": history.status,
            "departments_synced": len(dept_map),
            "employees_created": emp_result["created"],
            "employees_updated": emp_result["updated"],
            "total_employees": emp_result["total"],
            "punches_synced": res.inserted,
            "punches_duplicated": res.duplicated,
            "errors": emp_result["errors"],
            "message": f"Sincronización completada: {emp_result['total']} empleados y {res.inserted} marcaciones nuevas importadas."
        }
