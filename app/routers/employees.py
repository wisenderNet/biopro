from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, File
from sqlalchemy.orm import Session
from typing import List, Optional, Dict, Any
from datetime import date, timedelta
from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError
import logging
from app.database import get_db
from app.models.employee import Employee
from app.models.shift import Shift, EmployeeShift
from app.models.audit import AuditLog
from app.schemas.employee import EmployeeCreate, EmployeeUpdate, EmployeeOut, EmployeeImportResult
from app.services.file_importer import FileImporterService
from app.services.auth_service import AuthService
from app.config import settings
from app.services.shift_assignment import assign_shift, unassign_shift

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/employees", tags=["Empleados"])

def calculate_next_credentials(db: Session) -> Dict[str, str]:
    """
    Calcula automáticamente el siguiente PIN biométrico libre y el código de empleado consecutivo.
    Revisa los PINs en uso en el sistema y en el repositorio local de BioAccess (5442).
    """
    existing_pins = set()
    # PINs de empleados y PINs con marcaciones históricas: reutilizar un PIN haría que el
    # empleado nuevo herede marcaciones antiguas de otra persona.
    from app.models.attendance_raw import AttendanceRaw
    for col in (Employee.biometric_pin, AttendanceRaw.user_pin):
        for pin in db.query(col).distinct().all():
            if pin[0]:
                try:
                    existing_pins.add(int(str(pin[0]).strip()))
                except ValueError:
                    pass

    try:
        import psycopg2
        conn = psycopg2.connect(
            host=settings.BIOACCESS_DB_HOST,
            port=settings.BIOACCESS_DB_PORT,
            dbname=settings.BIOACCESS_DB_NAME,
            user=settings.BIOACCESS_DB_USER,
            password=settings.BIOACCESS_DB_PASSWORD,
            connect_timeout=2
        )
        try:
            cur = conn.cursor()
            cur.execute("SELECT pin FROM pers_person;")
            for r in cur.fetchall():
                if r[0]:
                    try:
                        existing_pins.add(int(str(r[0]).strip()))
                    except ValueError:
                        pass
        finally:
            conn.close()
    except Exception as e:
        logger.debug(f"Aviso al verificar PINs en BioAccess DB: {e}")

    # Encontrar el primer PIN numérico libre >= 1
    free_pin = 1
    while free_pin in existing_pins:
        free_pin += 1

    next_pin_str = str(free_pin)

    # Generar código de empleado único consecutivo
    existing_codes = {c[0].upper() for c in db.query(Employee.employee_code).all() if c[0]}
    code_counter = free_pin
    candidate_code = f"EMP-{code_counter:04d}"
    while candidate_code.upper() in existing_codes:
        code_counter += 1
        candidate_code = f"EMP-{code_counter:04d}"

    return {
        "next_pin": next_pin_str,
        "next_code": candidate_code
    }

@router.get("/next-available-credentials")
def get_next_available_credentials(db: Session = Depends(get_db), user=Depends(AuthService.require_module("employees"))):
    """Devuelve el siguiente PIN biométrico libre y el código de empleado consecutivo para creación."""
    return calculate_next_credentials(db)

@router.get("", response_model=List[EmployeeOut])
def list_employees(
    department_id: Optional[int] = None,
    is_active: Optional[bool] = None,
    search: Optional[str] = None,
    db: Session = Depends(get_db),
    user=Depends(AuthService.require_module("employees"))
):
    query = db.query(Employee)
    if department_id:
        query = query.filter(Employee.department_id == department_id)
    if is_active is not None:
        query = query.filter(Employee.is_active == is_active)
    if search:
        search_filter = f"%{search}%"
        query = query.filter(
            (Employee.first_name.ilike(search_filter)) |
            (Employee.last_name.ilike(search_filter)) |
            (Employee.employee_code.ilike(search_filter)) |
            (Employee.biometric_pin.ilike(search_filter))
        )
    return query.order_by(Employee.last_name.asc(), Employee.first_name.asc()).all()

@router.post("", response_model=EmployeeOut)
def create_employee(data: EmployeeCreate, db: Session = Depends(get_db), user=Depends(AuthService.require_module_write("employees"))):
    emp_data = data.model_dump()
    code_val = (emp_data.get("employee_code") or "").strip()
    pin_val = (emp_data.get("biometric_pin") or "").strip()
    if code_val == "Calculando...":
        code_val = ""
    if pin_val == "Calculando...":
        pin_val = ""

    if not code_val or not pin_val:
        creds = calculate_next_credentials(db)
        pin_val = pin_val or creds["next_pin"]
        code_val = code_val or creds["next_code"]

    # Un PIN o código escrito por el usuario nunca se cambia en silencio: el PIN debe coincidir
    # con el registrado en el SenseFace 2A o sus marcaciones no se asociarán.
    if db.query(Employee.id).filter(Employee.biometric_pin == pin_val).first():
        raise HTTPException(status_code=409, detail=f"El PIN biométrico '{pin_val}' ya está asignado a otro empleado.")
    if db.query(Employee.id).filter(Employee.employee_code == code_val).first():
        raise HTTPException(status_code=409, detail=f"El código de empleado '{code_val}' ya existe.")
    doc = (emp_data.get("document_id") or "").strip() or None
    if doc and db.query(Employee.id).filter(Employee.document_id == doc).first():
        raise HTTPException(status_code=409, detail=f"La cédula/documento '{doc}' ya está registrada.")

    emp_data.update({"employee_code": code_val, "biometric_pin": pin_val, "document_id": doc})
    emp = Employee(**emp_data)
    db.add(emp)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="El PIN, código o documento ya fue registrado por otro usuario. Intenta nuevamente.")
    db.refresh(emp)

    sync_warning = _push_employee(db, emp)
    db.add(AuditLog(
        user_id=user.id, action="CREATE", entity="employee", entity_id=str(emp.id),
        details=f"Empleado creado: {emp.full_name} (Código: {emp.employee_code}, PIN: {emp.biometric_pin})"
                + (f". Aviso biométrico: {sync_warning}" if sync_warning else "")
    ))
    db.commit()
    return emp


def _push_employee(db: Session, emp: Employee) -> Optional[str]:
    """Envía el empleado al biométrico. Devuelve un aviso si no se pudo (no bloquea la operación)."""
    try:
        from app.services.two_way_sync import TwoWaySyncService
        res = TwoWaySyncService.queue_employee_update(db, emp) or {}
        if isinstance(res, dict) and not res.get("ok", True):
            return res.get("error") or "No se pudo enviar al biométrico"
        return None
    except Exception as e:
        logger.warning(f"Aviso al encolar actualización hacia biométrico: {e}")
        return str(e)


@router.get("/{employee_id}", response_model=EmployeeOut)
def get_employee(employee_id: int, db: Session = Depends(get_db), user=Depends(AuthService.require_module("employees"))):
    emp = db.query(Employee).filter(Employee.id == employee_id).first()
    if not emp:
        raise HTTPException(status_code=404, detail="Empleado no encontrado")
    return emp

@router.put("/{employee_id}", response_model=EmployeeOut)
def update_employee(employee_id: int, data: EmployeeUpdate, db: Session = Depends(get_db), user=Depends(AuthService.require_module_write("employees"))):
    emp = db.query(Employee).filter(Employee.id == employee_id).first()
    if not emp:
        raise HTTPException(status_code=404, detail="Empleado no encontrado")

    update_dict = data.model_dump(exclude_unset=True)
    # Código de empleado y PIN biométrico son inmodificables al editar
    update_dict.pop("employee_code", None)
    update_dict.pop("biometric_pin", None)
    if "document_id" in update_dict:
        doc = (update_dict["document_id"] or "").strip() or None
        if doc and db.query(Employee.id).filter(Employee.document_id == doc, Employee.id != emp.id).first():
            raise HTTPException(status_code=409, detail=f"La cédula/documento '{doc}' ya está registrada en otro empleado.")
        update_dict["document_id"] = doc
    for field in ("first_name", "last_name"):
        if field in update_dict and not (update_dict[field] or "").strip():
            raise HTTPException(status_code=400, detail="Nombres y apellidos no pueden quedar vacíos.")

    recalc_needed = any(
        k in update_dict and update_dict[k] != getattr(emp, k)
        for k in ("generates_holiday_overtime", "is_active")
    )
    for k, v in update_dict.items():
        setattr(emp, k, v.strip() if isinstance(v, str) else v)

    db.flush()
    db.refresh(emp)
    sync_warning = _push_employee(db, emp)

    dept_label = emp.department.name if emp.department else "Sin asignar"
    db.add(AuditLog(
        user_id=user.id, action="UPDATE", entity="employee", entity_id=str(emp.id),
        details=f"Empleado modificado: {emp.full_name} (PIN: {emp.biometric_pin}, Depto: {dept_label})"
                + (f". Aviso biométrico: {sync_warning}" if sync_warning else "")
    ))
    db.commit()

    # Cambió una regla de cálculo del empleado: recalcular sus meses abiertos de inmediato
    if recalc_needed and emp.is_active:
        try:
            from app.services.attendance_engine import AttendanceCalculationEngine
            AttendanceCalculationEngine.recalculate_for_employee(db, emp.id)
        except Exception as e:
            logger.warning(f"Aviso al recalcular asistencia tras cambiar el perfil del empleado {emp.id}: {e}")

    db.refresh(emp)
    return emp

# =========================================================================
# REQUISITO 3: GESTIÓN DE TURNOS POR EMPLEADO (Ver, Asignar y Quitar)
# =========================================================================

class EmployeeShiftAddRequest(BaseModel):
    shift_id: int
    effective_from: Optional[date] = None
    effective_to: Optional[date] = None
    days_of_week: Optional[str] = "1,2,3,4,5"
    replace_previous: Optional[bool] = False

@router.get("/{employee_id}/shifts")
def get_employee_assigned_shifts(employee_id: int, db: Session = Depends(get_db), user=Depends(AuthService.require_module("employees"))):
    """Obtiene los turnos y jornadas activas asignadas a un empleado."""
    emp = db.query(Employee).filter(Employee.id == employee_id).first()
    if not emp:
        raise HTTPException(status_code=404, detail="Empleado no encontrado")

    from sqlalchemy import or_
    assignments = db.query(EmployeeShift).filter(
        EmployeeShift.employee_id == employee_id,
        EmployeeShift.is_active == True,
        or_(EmployeeShift.effective_to.is_(None), EmployeeShift.effective_to >= date.today())
    ).order_by(EmployeeShift.id.desc()).all()

    default_shift = db.query(Shift).filter(
        Shift.is_active == True,
        (Shift.code == "OFICINA_REGULAR") | (Shift.name.ilike("%Jornada Diurna Oficina%"))
    ).first() or db.query(Shift).filter(Shift.is_active == True).first()

    result = []
    for es in assignments:
        s = es.shift
        if s:
            result.append({
                "assignment_id": es.id,
                "shift_id": s.id,
                "shift_code": s.code,
                "shift_name": s.name,
                "entry_time": s.entry_time.strftime("%H:%M") if s.entry_time else "--:--",
                "exit_time": s.exit_time.strftime("%H:%M") if s.exit_time else "--:--",
                "is_overnight": s.is_overnight,
                "break_duration_minutes": s.break_duration_minutes,
                "effective_from": str(es.effective_from) if es.effective_from else None,
                "effective_to": str(es.effective_to) if es.effective_to else None,
                "days_of_week": es.days_of_week,
                "is_active": es.is_active
            })

    return {
        "employee_id": emp.id,
        "employee_name": emp.full_name,
        "employee_code": emp.employee_code,
        "biometric_pin": emp.biometric_pin,
        "total_assigned": len(result),
        "shifts": result,
        "default_shift": {
            "id": default_shift.id if default_shift else None,
            "name": default_shift.name if default_shift else "Jornada Diurna Oficina",
            "entry_time": default_shift.entry_time.strftime("%H:%M") if (default_shift and default_shift.entry_time) else "08:00",
            "exit_time": default_shift.exit_time.strftime("%H:%M") if (default_shift and default_shift.exit_time) else "17:00"
        } if default_shift else None
    }

@router.post("/{employee_id}/shifts")
def add_shift_to_employee(
    employee_id: int,
    data: EmployeeShiftAddRequest,
    db: Session = Depends(get_db),
    user=Depends(AuthService.require_module_write("employees"))
):
    """Asigna una jornada con vigencia. Reemplazar cierra las anteriores sin alterar el historial."""
    emp = db.query(Employee).filter(Employee.id == employee_id).first()
    if not emp:
        raise HTTPException(status_code=404, detail="Empleado no encontrado")
    shift = db.query(Shift).filter(Shift.id == data.shift_id).first()
    if not shift:
        raise HTTPException(status_code=404, detail="Turno no encontrado")

    eff_from = data.effective_from or date.today()
    try:
        assignment, recalc_from = assign_shift(db, employee_id, shift.id, eff_from, data.effective_to,
                                               data.days_of_week or "1,2,3,4,5", bool(data.replace_previous))
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))

    db.add(AuditLog(
        user_id=user.id, action="ASSIGN_SHIFT", entity="employee_shift", entity_id=str(employee_id),
        details=f"Turno '{shift.name}' asignado al empleado '{emp.full_name}' desde {eff_from}"
                + (" (reemplaza anteriores)" if data.replace_previous else "")
    ))
    db.commit()
    db.refresh(assignment)

    try:
        from app.services.attendance_engine import AttendanceCalculationEngine
        AttendanceCalculationEngine.recalculate_for_employee(db, employee_id, recalc_from)
    except Exception as e:
        logger.warning(f"Aviso al recalcular asistencias tras asignar turno a empleado: {e}")

    return {"message": f"Turno '{shift.name}' asignado exitosamente a {emp.full_name}", "assignment_id": assignment.id}

@router.delete("/{employee_id}/shifts/{assignment_id}")
def remove_shift_from_employee(
    employee_id: int,
    assignment_id: int,
    end_date: Optional[date] = Query(None, description="Último día en que rige el turno (por defecto, ayer)"),
    db: Session = Depends(get_db),
    user=Depends(AuthService.require_module_write("employees"))
):
    """Quita una jornada a partir de una fecha. Las fechas anteriores conservan ese turno."""
    assignment = db.query(EmployeeShift).filter(
        EmployeeShift.id == assignment_id, EmployeeShift.employee_id == employee_id
    ).first()
    if not assignment:
        raise HTTPException(status_code=404, detail="Asignación de turno no encontrada para este empleado")

    shift_name = assignment.shift.name if assignment.shift else f"Turno #{assignment.shift_id}"
    emp_name = assignment.employee.full_name if assignment.employee else f"Empleado #{employee_id}"
    deleted, recalc_from = unassign_shift(db, assignment, end_date)
    db.add(AuditLog(
        user_id=user.id, action="UNASSIGN_SHIFT", entity="employee_shift", entity_id=str(assignment_id),
        details=f"Turno '{shift_name}' quitado del empleado '{emp_name}' "
                + ("(nunca se aplicó: eliminado)" if deleted else f"(vigente hasta {recalc_from - timedelta(days=1)})")
    ))
    db.commit()

    try:
        from app.services.attendance_engine import AttendanceCalculationEngine
        AttendanceCalculationEngine.recalculate_for_employee(db, employee_id, recalc_from)
    except Exception as e:
        logger.warning(f"Aviso al recalcular asistencias tras quitar turno a empleado: {e}")

    return {"message": f"Turno '{shift_name}' quitado exitosamente de {emp_name}"}

@router.delete("/{employee_id}")
def delete_employee(employee_id: int, db: Session = Depends(get_db), user=Depends(AuthService.require_module_write("employees"))):
    emp = db.query(Employee).filter(Employee.id == employee_id).first()
    if not emp:
        raise HTTPException(status_code=404, detail="Empleado no encontrado")

    emp.is_active = False # Baja lógica segura
    db.flush()
    sync_warning = _push_employee(db, emp)
    if sync_warning:
        logger.warning(f"Aviso al encolar baja en biométrico: {sync_warning}")

    db.add(AuditLog(
        user_id=user.id,
        action="DEACTIVATE",
        entity="employee",
        entity_id=str(emp.id),
        details=f"Empleado desactivado: {emp.full_name}"
    ))
    db.commit()
    return {"message": "Empleado desactivado exitosamente"}

@router.post("/{employee_id}/activate")
def activate_employee(employee_id: int, db: Session = Depends(get_db), user=Depends(AuthService.require_module_write("employees"))):
    """Reactiva a un empleado dado de baja y encola su sincronización en el biométrico."""
    emp = db.query(Employee).filter(Employee.id == employee_id).first()
    if not emp:
        raise HTTPException(status_code=404, detail="Empleado no encontrado")

    emp.is_active = True
    db.flush()
    sync_warning = _push_employee(db, emp)
    if sync_warning:
        logger.warning(f"Aviso al encolar reactivación hacia biométrico: {sync_warning}")

    db.add(AuditLog(
        user_id=user.id,
        action="ACTIVATE",
        entity="employee",
        entity_id=str(emp.id),
        details=f"Empleado reactivado: {emp.full_name} (PIN: {emp.biometric_pin})"
    ))
    db.commit()
    return {"message": f"Empleado {emp.full_name} reactivado exitosamente"}

@router.post("/import", response_model=EmployeeImportResult)
async def import_employees(file: UploadFile = File(...), db: Session = Depends(get_db), user=Depends(AuthService.require_module_write("employees"))):
    content = await file.read()
    res = FileImporterService.import_employees_file(db, content, file.filename.lower())
    db.add(AuditLog(
        user_id=user.id,
        action="IMPORT",
        entity="employee",
        details=f"Importación masiva: {res.imported_count} creados, {res.updated_count} actualizados desde '{file.filename}'"
    ))
    db.commit()
    return res

@router.post("/sync-from-biometric")
def sync_employees_from_biometric(db: Session = Depends(get_db), user=Depends(AuthService.require_module_write("employees"))):
    """Sincroniza directamente todos los empleados y datos desde el repositorio del biométrico."""
    from app.services.biometric_import_service import BiometricImportService
    try:
        result = BiometricImportService.sync_from_biometric(db)
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=str(e))
    db.add(AuditLog(
        user_id=user.id,
        action="SYNC_BIOMETRIC",
        entity="employee",
        details=f"Sincronización directa desde biométrico: {result.get('total_employees')} empleados, {result.get('punches_synced')} marcaciones."
    ))
    db.commit()
    return result

@router.post("/sync-two-way")
def sync_two_way_endpoint(db: Session = Depends(get_db), user=Depends(AuthService.require_module_write("employees"))):
    """Sincronización bidireccional completa (Doble Vía) entre el sistema y el SenseFace 2A."""
    from app.services.two_way_sync import TwoWaySyncService
    result = TwoWaySyncService.sync_two_way(db)
    db.add(AuditLog(
        user_id=user.id,
        action="SYNC_TWO_WAY",
        entity="biometric",
        details=f"Sincronización doble vía: {result.get('uploaded', {}).get('queued_commands')} comandos encolados hacia biométrico, {result.get('downloaded', {}).get('total_employees')} empleados en sistema."
    ))
    db.commit()
    return result
