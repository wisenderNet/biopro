"""
Asignación de turnos con vigencia por fechas.

Regla central: el historial nunca se reescribe. Reemplazar un turno cierra la asignación
anterior el día previo al inicio del nuevo turno (effective_to), y quitar un turno lo cierra
en la fecha indicada. Solo se borra físicamente una asignación que nunca llegó a aplicarse.
"""
from datetime import date, timedelta
from typing import Optional, Tuple

from sqlalchemy.orm import Session

from app.models.shift import EmployeeShift

VALID_DAYS = {"1", "2", "3", "4", "5", "6", "7"}
DEFAULT_DAYS = "1,2,3,4,5"


def normalize_days(days: Optional[str]) -> str:
    items = sorted({d.strip() for d in (days or "").split(",") if d.strip() in VALID_DAYS}, key=int)
    if not items:
        raise ValueError("Debe seleccionar al menos un día de la semana (1=Lunes ... 7=Domingo).")
    return ",".join(items)


def assign_shift(db: Session, employee_id: int, shift_id: int, effective_from: date,
                 effective_to: Optional[date] = None, days_of_week: Optional[str] = None,
                 replace_previous: bool = False) -> Tuple[EmployeeShift, date]:
    """
    Crea (o ajusta) una asignación. Devuelve (asignación, fecha desde la cual recalcular).
    """
    if effective_to and effective_to < effective_from:
        raise ValueError("La fecha de fin de vigencia no puede ser anterior a la fecha de inicio.")
    days = normalize_days(days_of_week or DEFAULT_DAYS)
    recalc_from = effective_from

    current = db.query(EmployeeShift).filter(
        EmployeeShift.employee_id == employee_id,
        EmployeeShift.is_active == True
    ).all()

    if replace_previous:
        for a in current:
            if a.shift_id == shift_id:
                continue
            if a.effective_from >= effective_from:
                # Nunca se aplicó antes del nuevo turno: se anula
                a.is_active = False
            elif a.effective_to is None or a.effective_to >= effective_from:
                a.effective_to = effective_from - timedelta(days=1)

    same = next((a for a in current if a.shift_id == shift_id), None)
    if same and (same.effective_to is None or same.effective_to >= effective_from - timedelta(days=1)):
        # Misma jornada vigente: se extiende/ajusta sin perder su fecha de inicio original
        recalc_from = min(effective_from, same.effective_from)
        same.effective_from = min(same.effective_from, effective_from)
        same.effective_to = effective_to
        same.days_of_week = days
        assignment = same
    else:
        assignment = EmployeeShift(
            employee_id=employee_id, shift_id=shift_id, effective_from=effective_from,
            effective_to=effective_to, days_of_week=days, is_active=True
        )
        db.add(assignment)
    db.flush()
    return assignment, recalc_from


def unassign_shift(db: Session, assignment: EmployeeShift, end_date: Optional[date] = None) -> Tuple[bool, date]:
    """
    Quita una jornada a partir de end_date + 1 (por defecto, desde hoy). Devuelve
    (borrada_fisicamente, fecha desde la cual recalcular).
    """
    today = date.today()
    close_on = end_date if end_date is not None else today - timedelta(days=1)
    if assignment.effective_from > close_on:
        db.delete(assignment)
        db.flush()
        return True, assignment.effective_from
    assignment.effective_to = close_on if (assignment.effective_to is None or assignment.effective_to > close_on) \
        else assignment.effective_to
    db.flush()
    return False, close_on + timedelta(days=1)
