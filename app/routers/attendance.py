from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session
from typing import List, Optional
from datetime import date, datetime, timedelta
from app.database import get_db
from app.models.attendance_record import AttendanceProcessed, AttendanceCorrection
from app.models.employee import Employee
from app.models.audit import AuditLog
from app.models.payroll_period import PayrollPeriod
from app.schemas.attendance import AttendanceProcessedOut, AttendanceProcessRequest, AttendanceCorrectionCreate
from app.services.attendance_engine import AttendanceCalculationEngine
from app.services.auth_service import AuthService

router = APIRouter(prefix="/api/attendance", tags=["Control de Asistencia"])

DATETIME_FORMATS = (
    "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M",
    "%Y/%m/%d %H:%M:%S", "%Y/%m/%d %H:%M",
)

# Campos de minutos que un supervisor puede ajustar a mano (los que realmente salen en reportes)
EDITABLE_MINUTE_FIELDS = (
    "late_minutes", "early_departure_minutes", "total_worked_minutes", "regular_minutes",
    "overtime_25_minutes", "overtime_50_minutes", "overtime_100_minutes",
)
EDITABLE_STATUSES = ("present", "late", "early_departure", "absent", "missing_punch", "holiday", "leave", "rest_day")


def _parse_dt(value: str) -> Optional[datetime]:
    s = (value or "").strip()
    if not s:
        return None
    for fmt in DATETIME_FORMATS:
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            pass
    try:
        return datetime.fromisoformat(s.replace(" ", "T"))
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Formato de fecha y hora no válido: '{value}'. Use YYYY-MM-DD HH:MM")


@router.get("", response_model=List[AttendanceProcessedOut])
def list_processed_attendance(
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    employee_id: Optional[int] = None,
    department_id: Optional[int] = None,
    status: Optional[str] = None,
    limit: int = Query(5000, ge=1, le=20000),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    user=Depends(AuthService.require_module("attendance"))
):
    query = db.query(AttendanceProcessed).join(Employee)
    if start_date:
        query = query.filter(AttendanceProcessed.date >= start_date)
    if end_date:
        query = query.filter(AttendanceProcessed.date <= end_date)
    if employee_id:
        query = query.filter(AttendanceProcessed.employee_id == employee_id)
    if department_id:
        query = query.filter(Employee.department_id == department_id)
    if status:
        query = query.filter(AttendanceProcessed.status == status)

    return query.order_by(
        Employee.last_name.asc(), Employee.first_name.asc(), AttendanceProcessed.date.asc()
    ).offset(offset).limit(limit).all()


# =========================================================================
# PERÍODOS DE NÓMINA CERRADOS
# =========================================================================

class PayrollPeriodCreate(BaseModel):
    name: str
    start_date: date
    end_date: date
    notes: Optional[str] = None


@router.get("/periods")
def list_payroll_periods(db: Session = Depends(get_db), user=Depends(AuthService.require_module("attendance"))):
    periods = db.query(PayrollPeriod).order_by(PayrollPeriod.start_date.desc()).all()
    return [
        {"id": p.id, "name": p.name, "start_date": str(p.start_date), "end_date": str(p.end_date),
         "closed_at": p.closed_at.strftime("%Y-%m-%d %H:%M:%S") if p.closed_at else None, "notes": p.notes}
        for p in periods
    ]


@router.post("/periods")
def close_payroll_period(data: PayrollPeriodCreate, db: Session = Depends(get_db),
                         user=Depends(AuthService.require_role(["admin"]))):
    if data.end_date < data.start_date:
        raise HTTPException(status_code=400, detail="La fecha de fin no puede ser anterior a la de inicio.")
    overlap = db.query(PayrollPeriod).filter(
        PayrollPeriod.start_date <= data.end_date, PayrollPeriod.end_date >= data.start_date
    ).first()
    if overlap:
        raise HTTPException(status_code=400, detail=f"El rango se superpone con el período cerrado '{overlap.name}'.")
    p = PayrollPeriod(name=data.name.strip() or f"{data.start_date} a {data.end_date}",
                      start_date=data.start_date, end_date=data.end_date, closed_by=user.id, notes=data.notes)
    db.add(p)
    db.add(AuditLog(user_id=user.id, action="CLOSE_PERIOD", entity="payroll_period",
                    details=f"Período de nómina cerrado: {p.name} ({data.start_date} a {data.end_date})"))
    db.commit()
    db.refresh(p)
    return {"id": p.id, "message": f"Período '{p.name}' cerrado. Sus registros ya no se recalcularán."}


@router.delete("/periods/{period_id}")
def reopen_payroll_period(period_id: int, db: Session = Depends(get_db),
                          user=Depends(AuthService.require_role(["admin"]))):
    p = db.query(PayrollPeriod).filter(PayrollPeriod.id == period_id).first()
    if not p:
        raise HTTPException(status_code=404, detail="Período no encontrado")
    db.add(AuditLog(user_id=user.id, action="REOPEN_PERIOD", entity="payroll_period", entity_id=str(p.id),
                    details=f"Período de nómina reabierto: {p.name} ({p.start_date} a {p.end_date})"))
    db.delete(p)
    db.commit()
    return {"message": "Período reabierto. Los registros pueden volver a recalcularse."}


@router.get("/{record_id}", response_model=AttendanceProcessedOut)
def get_attendance_record(record_id: int, db: Session = Depends(get_db),
                          user=Depends(AuthService.require_module("attendance"))):
    rec = db.query(AttendanceProcessed).filter(AttendanceProcessed.id == record_id).first()
    if not rec:
        raise HTTPException(status_code=404, detail="Registro de asistencia no encontrado")
    return rec


@router.post("/sync-punches")
def sync_attendance_punches(db: Session = Depends(get_db),
                            user=Depends(AuthService.require_module_write("attendance"))):
    """
    Importa marcaciones nuevas desde el repositorio BioAccess, pide al equipo ADMS las
    marcaciones del último día y recalcula ayer y hoy (las jornadas nocturnas de ayer
    terminan hoy).
    """
    from app.services.biometric_import_service import BiometricImportService
    from app.services.zkteco_adms import ZKTecoADMSService

    try:
        res = BiometricImportService.sync_from_biometric(db)
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=str(e))

    ZKTecoADMSService.queue_attlog_query(db)

    today = date.today()
    AttendanceCalculationEngine.calculate_range(db, today - timedelta(days=1), today)

    db.add(AuditLog(user_id=user.id, action="SYNC_PUNCHES", entity="attendance_raw",
                    details=f"Sincronización manual: {res.get('punches_synced', 0)} marcaciones nuevas."))
    db.commit()
    return {
        "status": "success",
        "punches_synced": res.get("punches_synced", 0),
        "total_employees": res.get("total_employees", 0),
        "message": f"Sincronización completada: {res.get('punches_synced', 0)} marcaciones nuevas incorporadas."
    }


@router.post("/process")
def process_attendance(data: AttendanceProcessRequest, db: Session = Depends(get_db),
                       user=Depends(AuthService.require_module_write("attendance"))):
    if data.end_date < data.start_date:
        raise HTTPException(status_code=400, detail="La fecha final no puede ser anterior a la inicial.")
    if (data.end_date - data.start_date).days > 400:
        raise HTTPException(status_code=400, detail="El rango máximo de cálculo es de 400 días.")
    result = AttendanceCalculationEngine.calculate_range(
        db=db, start_date=data.start_date, end_date=data.end_date,
        employee_id=data.employee_id, department_id=data.department_id
    )
    db.add(AuditLog(user_id=user.id, action="CALCULATE", entity="attendance_processed",
                    details=f"Cálculo ejecutado para el rango {data.start_date} al {data.end_date}."))
    db.commit()
    return result


@router.post("/correct", response_model=AttendanceProcessedOut)
def correct_attendance(data: AttendanceCorrectionCreate, db: Session = Depends(get_db),
                       user=Depends(AuthService.require_module_write("attendance"))):
    record = db.query(AttendanceProcessed).filter(AttendanceProcessed.id == data.attendance_processed_id).first()
    if not record:
        raise HTTPException(status_code=404, detail="Registro de asistencia no encontrado")
    if not (data.reason or "").strip():
        raise HTTPException(status_code=400, detail="La justificación de la corrección es obligatoria.")
    if AttendanceCalculationEngine.is_period_closed(db, record.date):
        raise HTTPException(status_code=409, detail="El período de nómina de esta fecha está cerrado. Reábrelo para corregir.")

    field = (data.field_changed or "").strip()
    reason_by = f"{data.reason.strip()} (por {user.full_name})"

    if field == "both":
        old_val = f"{record.first_check_in.isoformat() if record.first_check_in else '--:--'}|" \
                  f"{record.last_check_out.isoformat() if record.last_check_out else '--:--'}"
    elif field in ("first_check_in", "last_check_out", "status") or field in EDITABLE_MINUTE_FIELDS:
        old_val = str(getattr(record, field, ""))
    else:
        raise HTTPException(status_code=400, detail=f"El campo '{field}' no se puede corregir manualmente.")

    try:
        if field in ("first_check_in", "last_check_out"):
            new_dt = _parse_dt(data.new_value)
            if field == "first_check_in":
                AttendanceCalculationEngine.apply_manual_punch_correction(db, record, new_check_in=new_dt, reason=reason_by)
            else:
                AttendanceCalculationEngine.apply_manual_punch_correction(db, record, new_check_out=new_dt, reason=reason_by)
        elif field == "both":
            parts = (data.new_value or "").split("|")
            if len(parts) != 2:
                raise HTTPException(status_code=400, detail="Formato esperado: 'entrada|salida'.")
            dt_in = _parse_dt(parts[0])
            dt_out = _parse_dt(parts[1])
            if not dt_in and not dt_out:
                raise HTTPException(status_code=400, detail="Debe indicar al menos la entrada o la salida.")
            AttendanceCalculationEngine.apply_manual_punch_correction(
                db, record, new_check_in=dt_in, new_check_out=dt_out, reason=reason_by)
        elif field in EDITABLE_MINUTE_FIELDS:
            try:
                minutes = int(str(data.new_value).strip())
            except ValueError:
                raise HTTPException(status_code=400, detail="El valor debe ser un número entero de minutos.")
            if minutes < 0 or minutes > 24 * 60:
                raise HTTPException(status_code=400, detail="Los minutos deben estar entre 0 y 1440.")
            setattr(record, field, minutes)
            record.is_manually_corrected = True
            record.notes = f"Corregido por {user.full_name}: {data.reason.strip()}"
        elif field == "status":
            value = (data.new_value or "").strip().lower()
            if value not in EDITABLE_STATUSES:
                raise HTTPException(status_code=400, detail=f"Estado no válido. Use: {', '.join(EDITABLE_STATUSES)}")
            record.status = value
            record.is_manually_corrected = True
            record.notes = f"Corregido por {user.full_name}: {data.reason.strip()}"
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))

    db.add(AttendanceCorrection(
        attendance_processed_id=record.id, user_id=user.id, field_changed=field,
        old_value=old_val[:255], new_value=(data.new_value or "")[:255], reason=data.reason.strip()
    ))
    db.add(AuditLog(
        user_id=user.id, action="CORRECTION", entity="attendance_processed", entity_id=str(record.id),
        details=f"Campo '{field}' cambiado de '{old_val}' a '{data.new_value}'. Motivo: {data.reason.strip()}"
    ))
    db.commit()
    db.refresh(record)
    return record
