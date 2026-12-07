from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, File
from sqlalchemy.orm import Session
from typing import List, Optional
from datetime import datetime, date
from app.database import get_db
from app.models.attendance_raw import AttendanceRaw
from app.models.audit import AuditLog
from app.schemas.attendance import AttendanceRawOut
from app.services.file_importer import FileImporterService
from app.services.auth_service import AuthService

router = APIRouter(prefix="/api/raw-logs", tags=["Marcaciones Crudas"])

from app.models.employee import Employee
from sqlalchemy import or_

@router.get("", response_model=List[AttendanceRawOut])
def list_raw_logs(
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    employee_id: Optional[int] = None,
    user_pin: Optional[str] = None,
    search: Optional[str] = None,
    device_id: Optional[int] = None,
    limit: int = Query(2000, ge=1, le=10000),
    db: Session = Depends(get_db),
    user=Depends(AuthService.require_module("raw_logs"))
):
    query = db.query(AttendanceRaw).join(AttendanceRaw.employee, isouter=True)
    if start_date:
        query = query.filter(AttendanceRaw.timestamp >= datetime.combine(start_date, datetime.min.time()))
    if end_date:
        query = query.filter(AttendanceRaw.timestamp <= datetime.combine(end_date, datetime.max.time()))
    if employee_id:
        query = query.filter(AttendanceRaw.employee_id == employee_id)
    if user_pin:
        query = query.filter(AttendanceRaw.user_pin == user_pin.strip())
    if search and search.strip():
        term = f"%{search.strip()}%"
        query = query.filter(
            or_(
                AttendanceRaw.user_pin.ilike(term),
                Employee.first_name.ilike(term),
                Employee.last_name.ilike(term),
                Employee.employee_code.ilike(term),
                Employee.document_id.ilike(term),
                (Employee.last_name + " " + Employee.first_name).ilike(term),
                (Employee.first_name + " " + Employee.last_name).ilike(term)
            )
        )
    if device_id:
        query = query.filter(AttendanceRaw.device_id == device_id)
        
    rows = query.order_by(AttendanceRaw.timestamp.desc()).limit(limit).all()
    from app.services.punch_roles import interpret_punches, ROLE_LABELS, DEVICE_STATE_LABELS
    roles = interpret_punches(db, rows)
    for r in rows:
        role = roles.get(r.id, "pending")
        r.interpreted_role = role
        r.interpreted_label = ROLE_LABELS[role]
        r.device_state_label = DEVICE_STATE_LABELS.get(r.punch_state, f"Estado {r.punch_state}")
    return rows

@router.post("/sync")
def sync_raw_logs(db: Session = Depends(get_db), user=Depends(AuthService.require_module_write("raw_logs"))):
    from fastapi import HTTPException
    from app.services.biometric_import_service import BiometricImportService
    try:
        return BiometricImportService.sync_from_biometric(db)
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=str(e))

@router.post("/import-file")
async def import_file(file: UploadFile = File(...), db: Session = Depends(get_db), user=Depends(AuthService.require_module_write("raw_logs"))):
    content = await file.read()
    res = FileImporterService.import_attlog_file(db, content, (file.filename or "archivo.txt").lower())
    db.add(AuditLog(
        user_id=user.id,
        action="IMPORT_FILE",
        entity="attendance_raw",
        details=f"Importación de archivo '{file.filename}': {res['inserted']} insertados, {res['duplicated']} duplicados."
    ))
    db.commit()
    return res
