from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks
from sqlalchemy.orm import Session
from typing import List, Optional
from datetime import date, timedelta
from app.database import get_db, SessionLocal
from app.models.shift import Shift, EmployeeShift
from app.models.employee import Employee
from app.models.audit import AuditLog
from app.schemas.shift import ShiftCreate, ShiftUpdate, ShiftOut, EmployeeShiftAssign, EmployeeShiftBulkAssign, EmployeeShiftOut
from app.services.auth_service import AuthService
from app.services.attendance_engine import AttendanceCalculationEngine
from app.services.shift_assignment import assign_shift, unassign_shift
import logging

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/shifts", tags=["Turnos y Horarios"])


def _validate_shift_values(values: dict) -> dict:
    """Valida coherencia del turno. Si la salida es anterior o igual a la entrada, es nocturno."""
    entry, exit_ = values.get("entry_time"), values.get("exit_time")
    if entry is not None and exit_ is not None:
        if entry == exit_:
            raise HTTPException(status_code=400, detail="La hora de entrada y la de salida no pueden ser iguales.")
        if exit_ < entry:
            values["is_overnight"] = True
    for f in ("grace_period_minutes", "late_tolerance_minutes", "early_departure_tolerance_minutes",
              "break_duration_minutes", "unmarked_break_penalty_minutes", "min_minutes_half_day"):
        v = values.get(f)
        if v is not None and (v < 0 or v > 720):
            raise HTTPException(status_code=400, detail=f"El valor de '{f}' debe estar entre 0 y 720 minutos.")
    ewm = values.get("expected_work_minutes")
    if ewm is not None and not (60 <= ewm <= 1440):
        raise HTTPException(status_code=400, detail="La jornada esperada debe estar entre 60 y 1440 minutos.")
    return values

@router.get("", response_model=List[ShiftOut])
def list_shifts(is_active: Optional[bool] = None, db: Session = Depends(get_db), user=Depends(AuthService.require_module("shifts"))):
    query = db.query(Shift)
    if is_active is not None:
        query = query.filter(Shift.is_active == is_active)
    return query.order_by(Shift.id.asc()).all()

@router.post("", response_model=ShiftOut)
def create_shift(data: ShiftCreate, db: Session = Depends(get_db), user=Depends(AuthService.require_module_write("shifts"))):
    if db.query(Shift).filter(Shift.code == data.code).first():
        raise HTTPException(status_code=400, detail="El código de turno ya existe.")
    
    shift = Shift(**_validate_shift_values(data.model_dump()))
    db.add(shift)
    db.commit()
    db.refresh(shift)

    db.add(AuditLog(
        user_id=user.id,
        action="CREATE",
        entity="shift",
        entity_id=str(shift.id),
        details=f"Turno configurado: {shift.name} ({shift.entry_time} a {shift.exit_time})"
    ))
    db.commit()
    return shift

def recalculate_shift_attendance_background(shift_id: int):
    """Recalcula asistencias en segundo plano sin bloquear la respuesta HTTP al usuario."""
    db = SessionLocal()
    try:
        from_date = (date.today() - timedelta(days=90)).replace(day=1)
        count = AttendanceCalculationEngine.recalculate_for_shift(db, shift_id, from_date=from_date)
        logger.info(f"Recálculo en segundo plano completado para turno {shift_id}: {count} registros actualizados.")
    except Exception as e:
        logger.warning(f"Aviso al recalcular asistencias en segundo plano tras actualizar turno {shift_id}: {e}")
    finally:
        db.close()

@router.put("/{shift_id}", response_model=ShiftOut)
def update_shift(
    shift_id: int,
    data: ShiftUpdate,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    user=Depends(AuthService.require_module_write("shifts"))
):
    shift = db.query(Shift).filter(Shift.id == shift_id).first()
    if not shift:
        raise HTTPException(status_code=404, detail="Turno no encontrado")
    
    update_data = data.model_dump(exclude_unset=True)
    if "code" in update_data:
        code_val = (update_data["code"] or "").strip()
        if not code_val:
            raise HTTPException(status_code=400, detail="El código del turno no puede estar vacío.")
        if code_val != shift.code:
            existing = db.query(Shift).filter(Shift.code == code_val, Shift.id != shift_id).first()
            if existing:
                raise HTTPException(status_code=400, detail="El código de turno ya existe.")
        update_data["code"] = code_val

    if "name" in update_data:
        name_val = (update_data["name"] or "").strip()
        if not name_val:
            raise HTTPException(status_code=400, detail="El nombre del turno no puede estar vacío.")
        update_data["name"] = name_val

    if "is_active" in update_data and update_data["is_active"] is False:
        if shift.code == "OFICINA_REGULAR" or "jornada diurna oficina" in (shift.name or "").lower():
            raise HTTPException(
                status_code=400,
                detail="El turno 'Jornada Diurna Oficina' es el horario predeterminado del sistema y no se puede desactivar."
            )

    merged = {"entry_time": shift.entry_time, "exit_time": shift.exit_time}
    merged.update(update_data)
    merged = _validate_shift_values(merged)
    if merged.get("is_overnight") and not update_data.get("is_overnight", shift.is_overnight):
        update_data["is_overnight"] = True

    for k, v in update_data.items():
        setattr(shift, k, v)

    db.add(AuditLog(
        user_id=user.id,
        action="UPDATE",
        entity="shift",
        entity_id=str(shift.id),
        details=f"Turno actualizado: {shift.name}"
    ))
    db.commit()
    db.refresh(shift)

    # Disparar recálculo de asistencias en segundo plano para respuesta inmediata al frontend (< 50ms)
    background_tasks.add_task(recalculate_shift_attendance_background, shift.id)

    return shift

@router.delete("/{shift_id}")
def delete_shift(shift_id: int, db: Session = Depends(get_db), user=Depends(AuthService.require_module_write("shifts"))):
    shift = db.query(Shift).filter(Shift.id == shift_id).first()
    if not shift:
        raise HTTPException(status_code=404, detail="Turno no encontrado")
    
    # Proteger el turno base predeterminado del sistema contra eliminación
    if shift.code == "OFICINA_REGULAR" or "jornada diurna oficina" in (shift.name or "").lower():
        raise HTTPException(
            status_code=400,
            detail="El turno 'Jornada Diurna Oficina' es el horario predeterminado del sistema y no se puede eliminar bajo ninguna circunstancia, ya que aplica por defecto a todos los empleados sin turno asignado."
        )

    # Verificar si está asignado a empleados activos
    assigned_count = db.query(EmployeeShift).filter(
        EmployeeShift.shift_id == shift_id,
        EmployeeShift.is_active == True
    ).count()
    if assigned_count > 0:
        raise HTTPException(
            status_code=400,
            detail=f"No se puede eliminar el turno '{shift.name}' porque tiene {assigned_count} empleado(s) asignado(s). Para eliminar este turno primero debe desasignar los empleados o, si ya no lo usa, puede desactivarlo con el botón 'Desactivar'."
        )

    from app.models.attendance_record import AttendanceProcessed
    history_count = db.query(AttendanceProcessed.id).filter(AttendanceProcessed.shift_id == shift_id).count()
    if history_count > 0:
        raise HTTPException(
            status_code=400,
            detail=f"El turno '{shift.name}' tiene {history_count} jornadas calculadas en el historial. "
                   "Para no alterar reportes pasados no se puede eliminar: desactívelo."
        )

    # Limpiar asignaciones antiguas sin historial para evitar violación de FK RESTRICT
    db.query(EmployeeShift).filter(EmployeeShift.shift_id == shift_id).delete()

    shift_name = shift.name
    db.delete(shift)
    
    db.add(AuditLog(
        user_id=user.id,
        action="DELETE",
        entity="shift",
        entity_id=str(shift_id),
        details=f"Turno eliminado: {shift_name}"
    ))
    db.commit()
    return {"message": f"Turno '{shift_name}' eliminado exitosamente"}

@router.get("/{shift_id}/employees")
def get_shift_employees(shift_id: int, db: Session = Depends(get_db), user=Depends(AuthService.require_module("shifts"))):
    shift = db.query(Shift).filter(Shift.id == shift_id).first()
    if not shift:
        raise HTTPException(status_code=404, detail="Turno no encontrado")

    assignments = db.query(EmployeeShift).filter(
        EmployeeShift.shift_id == shift_id,
        EmployeeShift.is_active == True
    ).order_by(EmployeeShift.id.desc()).all()

    result = []
    for es in assignments:
        emp = es.employee
        dept_name = emp.department.name if emp and emp.department else "Sin departamento"
        result.append({
            "id": es.id,
            "employee_id": emp.id if emp else None,
            "employee_code": emp.employee_code if emp else "",
            "biometric_pin": emp.biometric_pin if emp else "",
            "full_name": emp.full_name if emp else "Empleado Desconocido",
            "department": dept_name,
            "effective_from": str(es.effective_from),
            "effective_to": str(es.effective_to) if es.effective_to else None,
            "days_of_week": es.days_of_week,
            "is_active": es.is_active
        })

    return {
        "shift_id": shift.id,
        "shift_name": shift.name,
        "shift_code": shift.code,
        "total_assigned": len(result),
        "employees": result
    }

@router.delete("/assignments/{assignment_id}")
def remove_employee_assignment(assignment_id: int, end_date: Optional[date] = None, db: Session = Depends(get_db),
                               user=Depends(AuthService.require_module_write("shifts"))):
    assignment = db.query(EmployeeShift).filter(EmployeeShift.id == assignment_id).first()
    if not assignment:
        raise HTTPException(status_code=404, detail="Asignación de turno no encontrada")

    emp_id = assignment.employee_id
    emp_name = assignment.employee.full_name if assignment.employee else f"Empleado #{assignment.employee_id}"
    shift_name = assignment.shift.name if assignment.shift else f"Turno #{assignment.shift_id}"
    shift_id = assignment.shift_id

    deleted, recalc_from = unassign_shift(db, assignment, end_date)
    db.add(AuditLog(
        user_id=user.id, action="UNASSIGN_SHIFT", entity="employee_shift", entity_id=str(assignment_id),
        details=f"Empleado '{emp_name}' quitado de la jornada '{shift_name}' "
                + ("(nunca se aplicó: eliminado)" if deleted else f"(vigente hasta {recalc_from - timedelta(days=1)})")
    ))
    db.commit()

    try:
        AttendanceCalculationEngine.recalculate_for_employee(db, emp_id, recalc_from)
    except Exception as e:
        logger.warning(f"Aviso al recalcular asistencias tras desasignar turno: {e}")

    return {"message": f"Empleado '{emp_name}' quitado de la jornada exitosamente", "shift_id": shift_id}

@router.post("/assign", response_model=EmployeeShiftOut)
def assign_shift_to_employee(data: EmployeeShiftAssign, db: Session = Depends(get_db),
                             user=Depends(AuthService.require_module_write("shifts"))):
    emp = db.query(Employee).filter(Employee.id == data.employee_id).first()
    if not emp:
        raise HTTPException(status_code=404, detail="Empleado no encontrado")
    shift = db.query(Shift).filter(Shift.id == data.shift_id).first()
    if not shift:
        raise HTTPException(status_code=404, detail="Turno no encontrado")

    try:
        assignment, recalc_from = assign_shift(db, emp.id, shift.id, data.effective_from, data.effective_to,
                                               data.days_of_week, data.replace_previous)
        if not data.is_active:
            assignment.is_active = False
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))

    db.add(AuditLog(
        user_id=user.id, action="ASSIGN_SHIFT", entity="employee_shift", entity_id=str(assignment.id),
        details=f"Turno '{shift.name}' asignado a '{emp.full_name}' desde {data.effective_from}"
    ))
    db.commit()
    db.refresh(assignment)

    try:
        AttendanceCalculationEngine.recalculate_for_employee(db, data.employee_id, recalc_from)
    except Exception as e:
        logger.warning(f"Aviso al recalcular asistencias tras asignar turno: {e}")

    return assignment


@router.post("/assign-bulk")
def assign_shift_bulk(data: EmployeeShiftBulkAssign, db: Session = Depends(get_db),
                      user=Depends(AuthService.require_module_write("shifts"))):
    shift = db.query(Shift).filter(Shift.id == data.shift_id).first()
    if not shift:
        raise HTTPException(status_code=404, detail="Turno no encontrado")
    if not data.employee_ids:
        raise HTTPException(status_code=400, detail="Debe seleccionar al menos un empleado.")
    employees = db.query(Employee).filter(Employee.id.in_(data.employee_ids)).all()
    if not employees:
        raise HTTPException(status_code=404, detail="No se encontraron los empleados especificados.")

    recalc = {}
    try:
        for emp in employees:
            a, recalc_from = assign_shift(db, emp.id, shift.id, data.effective_from, data.effective_to,
                                          data.days_of_week, data.replace_previous)
            if not data.is_active:
                a.is_active = False
            recalc[emp.id] = recalc_from
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))

    db.add(AuditLog(
        user_id=user.id, action="BULK_ASSIGN_SHIFT", entity="employee_shift", entity_id=str(shift.id),
        details=f"Turno '{shift.name}' asignado masivamente a {len(employees)} empleado(s) desde {data.effective_from}"
    ))
    db.commit()

    for emp_id, recalc_from in recalc.items():
        try:
            AttendanceCalculationEngine.recalculate_for_employee(db, emp_id, recalc_from)
        except Exception as e:
            logger.warning(f"Aviso al recalcular asistencias tras asignación masiva (empleado {emp_id}): {e}")

    return {"message": f"Turno '{shift.name}' asignado exitosamente a {len(employees)} empleado(s)",
            "assigned_count": len(employees)}
