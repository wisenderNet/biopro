from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from typing import List, Optional
from datetime import date
from app.database import get_db
from app.models.leave import Leave
from app.models.employee import Employee
from app.models.audit import AuditLog
from app.schemas.leave import LeaveCreate, LeaveUpdate, LeaveOut, LEAVE_TYPES, LEAVE_STATUSES
from app.services.auth_service import AuthService
from app.services.attendance_engine import AttendanceCalculationEngine

router = APIRouter(prefix="/api/leaves", tags=["Permisos y Vacaciones"])


def _out(l: Leave) -> dict:
    return {
        "id": l.id, "employee_id": l.employee_id,
        "employee_name": f"{l.employee.last_name}, {l.employee.first_name}" if l.employee else None,
        "leave_type": l.leave_type, "start_date": l.start_date, "end_date": l.end_date,
        "reason": l.reason, "status": l.status, "approved_by": l.approved_by, "created_at": l.created_at,
    }


def _recalc(db: Session, employee_id: int, start: date, end: date) -> None:
    today = date.today()
    end = min(end, today)
    if start > end:
        return
    AttendanceCalculationEngine.calculate_range(db, start, end, employee_id=employee_id)


@router.get("", response_model=List[LeaveOut])
def list_leaves(
    employee_id: Optional[int] = None,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    status: Optional[str] = None,
    limit: int = Query(500, ge=1, le=5000),
    db: Session = Depends(get_db),
    user=Depends(AuthService.require_module("attendance"))
):
    q = db.query(Leave)
    if employee_id:
        q = q.filter(Leave.employee_id == employee_id)
    if start_date:
        q = q.filter(Leave.end_date >= start_date)
    if end_date:
        q = q.filter(Leave.start_date <= end_date)
    if status:
        q = q.filter(Leave.status == status)
    return [_out(l) for l in q.order_by(Leave.start_date.desc()).limit(limit).all()]


@router.get("/types")
def leave_types(user=Depends(AuthService.require_user)):
    return {"types": list(LEAVE_TYPES), "statuses": list(LEAVE_STATUSES)}


@router.post("", response_model=LeaveOut)
def create_leave(data: LeaveCreate, db: Session = Depends(get_db),
                 user=Depends(AuthService.require_module_write("attendance"))):
    emp = db.query(Employee).filter(Employee.id == data.employee_id).first()
    if not emp:
        raise HTTPException(status_code=404, detail="Empleado no encontrado")
    leave = Leave(
        employee_id=emp.id, leave_type=data.leave_type, start_date=data.start_date, end_date=data.end_date,
        reason=(data.reason or "").strip() or None, status=data.status,
        approved_by=user.full_name if data.status == "approved" else None
    )
    db.add(leave)
    db.add(AuditLog(user_id=user.id, action="CREATE", entity="leave", entity_id=str(emp.id),
                    details=f"Permiso '{data.leave_type}' ({data.status}) para {emp.full_name}: {data.start_date} a {data.end_date}"))
    db.commit()
    db.refresh(leave)
    _recalc(db, emp.id, leave.start_date, leave.end_date)
    return _out(leave)


@router.put("/{leave_id}", response_model=LeaveOut)
def update_leave(leave_id: int, data: LeaveUpdate, db: Session = Depends(get_db),
                 user=Depends(AuthService.require_module_write("attendance"))):
    leave = db.query(Leave).filter(Leave.id == leave_id).first()
    if not leave:
        raise HTTPException(status_code=404, detail="Permiso no encontrado")
    old_start, old_end = leave.start_date, leave.end_date
    merged = LeaveCreate(
        employee_id=leave.employee_id,
        leave_type=data.leave_type if data.leave_type is not None else leave.leave_type,
        start_date=data.start_date or leave.start_date,
        end_date=data.end_date or leave.end_date,
        reason=data.reason if data.reason is not None else leave.reason,
        status=data.status if data.status is not None else leave.status,
    )
    leave.leave_type, leave.start_date, leave.end_date = merged.leave_type, merged.start_date, merged.end_date
    leave.reason, leave.status = merged.reason, merged.status
    if merged.status == "approved" and not leave.approved_by:
        leave.approved_by = user.full_name
    db.add(AuditLog(user_id=user.id, action="UPDATE", entity="leave", entity_id=str(leave.id),
                    details=f"Permiso actualizado: {leave.leave_type} ({leave.status}) {leave.start_date} a {leave.end_date}"))
    db.commit()
    db.refresh(leave)
    _recalc(db, leave.employee_id, min(old_start, leave.start_date), max(old_end, leave.end_date))
    return _out(leave)


@router.delete("/{leave_id}")
def delete_leave(leave_id: int, db: Session = Depends(get_db),
                 user=Depends(AuthService.require_module_write("attendance"))):
    leave = db.query(Leave).filter(Leave.id == leave_id).first()
    if not leave:
        raise HTTPException(status_code=404, detail="Permiso no encontrado")
    emp_id, start, end = leave.employee_id, leave.start_date, leave.end_date
    db.delete(leave)
    db.add(AuditLog(user_id=user.id, action="DELETE", entity="leave", entity_id=str(leave_id),
                    details=f"Permiso eliminado ({start} a {end}) del empleado #{emp_id}"))
    db.commit()
    _recalc(db, emp_id, start, end)
    return {"message": "Permiso eliminado y asistencia recalculada."}
