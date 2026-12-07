from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks
from sqlalchemy.orm import Session
from typing import List, Optional
from datetime import date
from app.database import get_db, SessionLocal
from app.models.holiday import Holiday
from app.models.employee import Employee
from app.models.audit import AuditLog
from app.schemas.holiday import HolidayCreate, HolidayUpdate, HolidayOut
from app.services.auth_service import AuthService
from app.services.attendance_engine import AttendanceCalculationEngine
import logging

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/holidays", tags=["Feriados y Días No Laborables"])

def _occurrences(target_date: date, recurring: bool) -> list:
    """Fechas a recalcular: la registrada y, si es recurrente, la del año actual."""
    dates = {target_date}
    if recurring:
        today = date.today()
        try:
            dates.add(target_date.replace(year=today.year))
        except ValueError:  # 29 de febrero en año no bisiesto
            pass
    return sorted(d for d in dates if d <= date.today())


def recalculate_holiday_date_background(target_date: date, recurring: bool = False):
    """Reprocesa en segundo plano la asistencia de todos los empleados para las fechas del feriado.
    Respeta correcciones manuales y períodos de nómina cerrados."""
    db = SessionLocal()
    try:
        for d in _occurrences(target_date, recurring):
            res = AttendanceCalculationEngine.calculate_range(db, d, d)
            logger.info(f"Recálculo por feriado {d} completado para {res['employees_count']} empleados.")
    except Exception as e:
        logger.warning(f"Error al recalcular asistencias por feriado {target_date}: {e}")
    finally:
        db.close()

@router.get("", response_model=List[HolidayOut])
def list_holidays(year: Optional[int] = None, db: Session = Depends(get_db), user=Depends(AuthService.require_module("shifts"))):
    query = db.query(Holiday)
    if year:
        from sqlalchemy import extract, or_
        query = query.filter(
            or_(
                extract('year', Holiday.date) == year,
                Holiday.is_recurring == True
            )
        )
    return query.order_by(Holiday.date.asc()).all()

@router.post("", response_model=HolidayOut)
def create_holiday(data: HolidayCreate, background_tasks: BackgroundTasks, db: Session = Depends(get_db), user=Depends(AuthService.require_module_write("shifts"))):
    name_val = (data.name or "").strip()
    if not name_val:
        raise HTTPException(status_code=400, detail="El nombre del feriado no puede estar vacío.")

    existing = db.query(Holiday).filter(Holiday.date == data.date).first()
    if existing:
        raise HTTPException(status_code=400, detail=f"Ya existe un feriado registrado para la fecha {data.date}: '{existing.name}'")

    holiday = Holiday(
        name=name_val,
        date=data.date,
        is_recurring=bool(data.is_recurring)
    )
    db.add(holiday)
    db.commit()
    db.refresh(holiday)

    db.add(AuditLog(
        user_id=user.id,
        action="CREATE",
        entity="holiday",
        entity_id=str(holiday.id),
        details=f"Feriado registrado: {holiday.name} ({holiday.date}) [Recurrente: {holiday.is_recurring}]"
    ))
    db.commit()

    background_tasks.add_task(recalculate_holiday_date_background, holiday.date, holiday.is_recurring)
    return holiday

@router.put("/{holiday_id}", response_model=HolidayOut)
def update_holiday(holiday_id: int, data: HolidayUpdate, background_tasks: BackgroundTasks, db: Session = Depends(get_db), user=Depends(AuthService.require_module_write("shifts"))):
    holiday = db.query(Holiday).filter(Holiday.id == holiday_id).first()
    if not holiday:
        raise HTTPException(status_code=404, detail="Feriado no encontrado")

    old_date = holiday.date
    old_recurring = bool(holiday.is_recurring)
    if data.name is not None:
        name_val = data.name.strip()
        if not name_val:
            raise HTTPException(status_code=400, detail="El nombre del feriado no puede estar vacío.")
        holiday.name = name_val

    if data.date is not None and data.date != holiday.date:
        dup = db.query(Holiday).filter(Holiday.date == data.date, Holiday.id != holiday_id).first()
        if dup:
            raise HTTPException(status_code=400, detail=f"Ya existe otro feriado para la fecha {data.date}: '{dup.name}'")
        holiday.date = data.date

    if data.is_recurring is not None:
        holiday.is_recurring = bool(data.is_recurring)

    db.add(AuditLog(
        user_id=user.id,
        action="UPDATE",
        entity="holiday",
        entity_id=str(holiday.id),
        details=f"Feriado actualizado: {holiday.name} ({holiday.date}) [Recurrente: {holiday.is_recurring}]"
    ))
    db.commit()
    db.refresh(holiday)

    background_tasks.add_task(recalculate_holiday_date_background, old_date, old_recurring)
    if holiday.date != old_date or holiday.is_recurring != old_recurring:
        background_tasks.add_task(recalculate_holiday_date_background, holiday.date, holiday.is_recurring)

    return holiday

@router.delete("/{holiday_id}")
def delete_holiday(holiday_id: int, background_tasks: BackgroundTasks, db: Session = Depends(get_db), user=Depends(AuthService.require_module_write("shifts"))):
    holiday = db.query(Holiday).filter(Holiday.id == holiday_id).first()
    if not holiday:
        raise HTTPException(status_code=404, detail="Feriado no encontrado")

    h_date = holiday.date
    h_name = holiday.name
    h_recurring = bool(holiday.is_recurring)
    db.delete(holiday)

    db.add(AuditLog(
        user_id=user.id,
        action="DELETE",
        entity="holiday",
        entity_id=str(holiday_id),
        details=f"Feriado eliminado: {h_name} ({h_date})"
    ))
    db.commit()

    background_tasks.add_task(recalculate_holiday_date_background, h_date, h_recurring)
    return {"message": f"Feriado '{h_name}' eliminado exitosamente"}
