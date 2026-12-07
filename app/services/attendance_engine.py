import logging
import threading
from dataclasses import dataclass, field
from datetime import datetime, date, time, timedelta
from typing import Optional, List, Dict, Any, Tuple

from sqlalchemy.orm import Session
from sqlalchemy import or_, and_, extract
from sqlalchemy.exc import IntegrityError

from app.models.employee import Employee
from app.models.shift import Shift, EmployeeShift
from app.models.attendance_raw import AttendanceRaw
from app.models.attendance_record import AttendanceProcessed
from app.models.leave import Leave
from app.models.holiday import Holiday
from app.models.payroll_period import PayrollPeriod
from app.utils import get_ecuador_now

logger = logging.getLogger(__name__)

# Serializa los cálculos dentro del proceso (scheduler + peticiones HTTP) para evitar
# inserciones duplicadas del mismo empleado/fecha (uq_employee_date_attendance).
_CALC_LOCK = threading.RLock()

# Parámetros del emparejamiento de marcaciones
WINDOW_BEFORE_ENTRY = timedelta(hours=3)
WINDOW_AFTER_EXIT = timedelta(hours=4)
DEBOUNCE_SECONDS = 180
MIN_CHECKOUT_INTERVAL_MINUTES = 15
DAY_SHIFT_CUTOFF = time(18, 0)
MAX_NIGHT_CHAIN_DAYS = 7

DAY_NAMES = {6: "Sábado", 7: "Domingo"}

METRIC_FIELDS = (
    "break_minutes", "total_worked_minutes", "regular_minutes", "late_minutes",
    "early_departure_minutes", "overtime_day_minutes", "overtime_night_minutes",
    "overtime_25_minutes", "overtime_50_minutes", "overtime_100_minutes",
)


def is_planta_shift(shift: Optional[Shift]) -> bool:
    if not shift:
        return False
    return "planta" in (shift.code or "").lower() or "planta" in (shift.name or "").lower()


def shift_crosses_midnight(shift: Shift) -> bool:
    """Un turno es nocturno si está marcado así o si su salida es anterior/igual a su entrada."""
    return bool(shift.is_overnight) or (shift.exit_time is not None and shift.entry_time is not None
                                        and shift.exit_time <= shift.entry_time)


def scheduled_bounds(shift: Shift, target_date: date) -> Tuple[datetime, datetime]:
    entry = datetime.combine(target_date, shift.entry_time)
    exit_day = target_date + timedelta(days=1) if shift_crosses_midnight(shift) else target_date
    return entry, datetime.combine(exit_day, shift.exit_time)


@dataclass
class DayResolution:
    """Resultado de emparejar las marcaciones de un empleado con su turno para un día."""
    target_date: date
    shift: Optional[Shift]
    assignment: Optional[EmployeeShift]
    punches: List[AttendanceRaw] = field(default_factory=list)       # tras eliminar rebotes
    window_raw: List[AttendanceRaw] = field(default_factory=list)    # todas las marcaciones del día/ventana
    carried_from_previous_night: bool = False


class AttendanceCalculationEngine:
    # ------------------------------------------------------------------
    # Consultas auxiliares
    # ------------------------------------------------------------------
    @classmethod
    def _effective_assignments(cls, db: Session, employee_id: int, target_date: date) -> List[EmployeeShift]:
        return db.query(EmployeeShift).filter(
            EmployeeShift.employee_id == employee_id,
            EmployeeShift.is_active == True,
            EmployeeShift.effective_from <= target_date,
            or_(EmployeeShift.effective_to.is_(None), EmployeeShift.effective_to >= target_date)
        ).order_by(EmployeeShift.id.asc()).all()

    @classmethod
    def _default_shift(cls, db: Session) -> Optional[Shift]:
        default_shift = db.query(Shift).filter(
            Shift.is_active == True,
            or_(Shift.code == "OFICINA_REGULAR", Shift.name.ilike("%Jornada Diurna Oficina%"))
        ).order_by(Shift.id.asc()).first()
        if default_shift:
            return default_shift
        return (db.query(Shift).filter(Shift.is_active == True, Shift.is_overnight == False).order_by(Shift.id.asc()).first()
                or db.query(Shift).filter(Shift.is_active == True).order_by(Shift.id.asc()).first())

    @classmethod
    def is_period_closed(cls, db: Session, target_date: date) -> bool:
        return db.query(PayrollPeriod.id).filter(
            PayrollPeriod.start_date <= target_date,
            PayrollPeriod.end_date >= target_date
        ).first() is not None

    @classmethod
    def get_active_leave(cls, db: Session, employee_id: int, target_date: date) -> Optional[Leave]:
        return db.query(Leave).filter(
            Leave.employee_id == employee_id,
            Leave.status == "approved",
            Leave.start_date <= target_date,
            Leave.end_date >= target_date
        ).first()

    @classmethod
    def is_holiday(cls, db: Session, target_date: date) -> Optional[Holiday]:
        exact = db.query(Holiday).filter(Holiday.date == target_date).first()
        if exact:
            return exact
        return db.query(Holiday).filter(
            Holiday.is_recurring == True,
            extract('month', Holiday.date) == target_date.month,
            extract('day', Holiday.date) == target_date.day
        ).first()

    @classmethod
    def _punches_between(cls, db: Session, employee: Employee, start: datetime, end: datetime) -> List[AttendanceRaw]:
        return db.query(AttendanceRaw).filter(
            or_(AttendanceRaw.employee_id == employee.id, AttendanceRaw.user_pin == employee.biometric_pin),
            AttendanceRaw.timestamp >= start,
            AttendanceRaw.timestamp <= end
        ).order_by(AttendanceRaw.timestamp.asc(), AttendanceRaw.id.asc()).all()

    @staticmethod
    def _debounce(raw_punches: List[AttendanceRaw]) -> List[AttendanceRaw]:
        """Elimina toques repetidos (menos de 3 minutos entre marcaciones consecutivas)."""
        punches: List[AttendanceRaw] = []
        for p in raw_punches:
            if not punches or (p.timestamp - punches[-1].timestamp).total_seconds() >= DEBOUNCE_SECONDS:
                punches.append(p)
        return punches

    # ------------------------------------------------------------------
    # Selección de turno
    # ------------------------------------------------------------------
    @classmethod
    def get_employee_shift_for_date(cls, db: Session, employee_id: int, target_date: date,
                                    first_punch_time: Optional[datetime] = None,
                                    last_punch_time: Optional[datetime] = None) -> Optional[Shift]:
        shift, _ = cls._select_shift(db, employee_id, target_date, first_punch_time, last_punch_time)
        return shift

    @classmethod
    def _select_shift(cls, db: Session, employee_id: int, target_date: date,
                      first_punch_time: Optional[datetime] = None,
                      last_punch_time: Optional[datetime] = None) -> Tuple[Optional[Shift], Optional[EmployeeShift]]:
        """
        Devuelve (turno, asignación) vigente para la fecha. Solo considera asignaciones cuyo rango
        effective_from/effective_to incluye la fecha: un turno nuevo nunca se aplica a fechas
        anteriores a su inicio. Con varios turnos (rotativos) elige según la hora real de entrada.
        """
        assignments = [a for a in cls._effective_assignments(db, employee_id, target_date)
                       if a.shift and a.shift.is_active]
        if not assignments:
            return cls._default_shift(db), None

        if len(assignments) == 1:
            return assignments[0].shift, assignments[0]

        by_shift = {a.shift.id: a for a in assignments}
        active_shifts = [a.shift for a in assignments]

        if first_punch_time is None:
            for s in active_shifts:
                if not shift_crosses_midnight(s):
                    return s, by_shift[s.id]
            return active_shifts[0], by_shift[active_shifts[0].id]

        eligible = active_shifts
        if first_punch_time.time() < DAY_SHIFT_CUTOFF:
            day_shifts = [s for s in active_shifts if not shift_crosses_midnight(s)]
            if day_shifts:
                eligible = day_shifts

        candidates = sorted(
            ((abs((first_punch_time - datetime.combine(target_date, s.entry_time)).total_seconds()), s) for s in eligible),
            key=lambda x: x[0]
        )
        best_diff, best_shift = candidates[0]

        same_day_weekend = (
            target_date.isoweekday() in (6, 7) and first_punch_time.date() == target_date
            and last_punch_time is not None and last_punch_time.date() == target_date
        )

        tied = [s for diff, s in candidates if abs(diff - best_diff) <= 1800]
        if len(tied) > 1 and last_punch_time is not None:
            if same_day_weekend:
                planta = next((s for s in tied if is_planta_shift(s)), None)
                if planta:
                    return planta, by_shift[planta.id]
            best_exit, winner = None, None
            for s in tied:
                _, sched_exit = scheduled_bounds(s, target_date)
                diff_out = abs((last_punch_time - sched_exit).total_seconds())
                if best_exit is None or diff_out < best_exit:
                    best_exit, winner = diff_out, s
            if winner:
                return winner, by_shift[winner.id]

        if same_day_weekend:
            planta = next((s for s in active_shifts if is_planta_shift(s)), None)
            if planta:
                return planta, by_shift[planta.id]

        return best_shift, by_shift[best_shift.id]

    # ------------------------------------------------------------------
    # Emparejamiento de marcaciones (sin escribir en base de datos)
    # ------------------------------------------------------------------
    @classmethod
    def resolve_day(cls, db: Session, employee: Employee, target_date: date,
                    cache: Optional[Dict[Tuple[int, date], DayResolution]] = None,
                    _depth: int = MAX_NIGHT_CHAIN_DAYS) -> DayResolution:
        """
        Determina el turno y las marcaciones que corresponden al día, descontando las que ya
        pertenecen a la jornada nocturna del día anterior. Esa jornada se resuelve aquí mismo
        (no depende de que el día anterior haya sido calculado antes), lo que evita confundir la
        salida de las 08:00 de un nocturno con la entrada de un turno diurno.
        """
        key = (employee.id, target_date)
        if cache is not None and key in cache:
            return cache[key]

        claimed_until: Optional[datetime] = None
        carried = False
        prev_date = target_date - timedelta(days=1)

        prev_record = db.query(AttendanceProcessed).filter(
            AttendanceProcessed.employee_id == employee.id,
            AttendanceProcessed.date == prev_date
        ).first()
        trust_prev_record = prev_record is not None and (
            prev_record.is_manually_corrected or cls.is_period_closed(db, prev_date)
        )

        if trust_prev_record:
            if prev_record.shift and shift_crosses_midnight(prev_record.shift) and prev_record.last_check_out \
                    and prev_record.last_check_out.date() == target_date:
                claimed_until = prev_record.last_check_out
        elif _depth > 0:
            prev = cls.resolve_day(db, employee, prev_date, cache, _depth - 1)
            if prev.shift and shift_crosses_midnight(prev.shift) and prev.window_raw:
                last_prev = max(p.timestamp for p in prev.window_raw)
                if last_prev.date() == target_date:
                    claimed_until = last_prev
        elif prev_record and prev_record.shift and shift_crosses_midnight(prev_record.shift) \
                and prev_record.last_check_out and prev_record.last_check_out.date() == target_date:
            claimed_until = prev_record.last_check_out

        if claimed_until is not None:
            carried = True

        day_start = datetime.combine(target_date, time(0, 0, 0))
        day_end = datetime.combine(target_date, time(23, 59, 59))
        same_day = [p for p in cls._punches_between(db, employee, day_start, day_end)
                    if claimed_until is None or p.timestamp > claimed_until]

        first_punch = same_day[0].timestamp if same_day else None
        last_punch = same_day[-1].timestamp if len(same_day) > 1 else None
        shift, assignment = cls._select_shift(db, employee.id, target_date, first_punch, last_punch)

        window_raw: List[AttendanceRaw] = []
        if shift:
            entry, exit_ = scheduled_bounds(shift, target_date)
            w_start = entry - WINDOW_BEFORE_ENTRY
            w_end = exit_ + WINDOW_AFTER_EXIT
            if shift_crosses_midnight(shift):
                window_raw = [p for p in cls._punches_between(db, employee, max(w_start, day_start), w_end)
                              if claimed_until is None or p.timestamp > claimed_until]
            else:
                window_raw = [p for p in same_day if w_start <= p.timestamp <= w_end]

        res = DayResolution(
            target_date=target_date,
            shift=shift,
            assignment=assignment,
            punches=cls._debounce(window_raw),
            window_raw=window_raw,
            carried_from_previous_night=carried,
        )
        if cache is not None:
            cache[key] = res
        return res

    # ------------------------------------------------------------------
    # Cálculo de métricas (compartido por el motor y la corrección manual)
    # ------------------------------------------------------------------
    @classmethod
    def _is_scheduled_day(cls, db: Session, employee_id: int, shift: Optional[Shift],
                          assignment: Optional[EmployeeShift], target_date: date) -> bool:
        if assignment is None and shift is not None:
            assignment = next((a for a in cls._effective_assignments(db, employee_id, target_date)
                               if a.shift_id == shift.id), None)
        if assignment is None:
            return target_date.isoweekday() <= 5 if shift is None else True
        allowed = [int(d.strip()) for d in (assignment.days_of_week or "").split(",") if d.strip().isdigit()]
        return target_date.isoweekday() in (allowed or [1, 2, 3, 4, 5, 6, 7])

    @staticmethod
    def _classify_day(holiday: Optional[Holiday], isoweekday: int, is_scheduled_day: bool) -> Tuple[str, str]:
        if holiday:
            return "holiday", f"Feriado: {holiday.name}"
        if isoweekday in (6, 7) or not is_scheduled_day:
            return "weekend", f"Fin de Semana ({DAY_NAMES.get(isoweekday, 'Día de Descanso')})"
        return "regular", "Día Regular"

    @classmethod
    def expected_late_minutes(cls, shift: Optional[Shift], target_date: date, first_in: Optional[datetime],
                              counts_punctuality: bool) -> int:
        if not shift or not first_in or not counts_punctuality:
            return 0
        entry, _ = scheduled_bounds(shift, target_date)
        diff = (first_in - entry).total_seconds() / 60
        return int(diff) if diff > shift.grace_period_minutes else 0

    @classmethod
    def _apply_metrics(cls, db: Session, rec: AttendanceProcessed, employee: Optional[Employee],
                       shift: Optional[Shift], assignment: Optional[EmployeeShift],
                       first_in: datetime, last_out: datetime,
                       real_break: Optional[Tuple[datetime, datetime]]) -> None:
        """Calcula horas, atrasos y sobretiempos de una jornada con entrada y salida."""
        target_date = rec.date
        isoweekday = target_date.isoweekday()
        holiday = cls.is_holiday(db, target_date)
        is_scheduled_day = cls._is_scheduled_day(db, rec.employee_id, shift, assignment, target_date)
        day_type, origin_ref = cls._classify_day(holiday, isoweekday, is_scheduled_day)

        if shift:
            sched_entry, sched_exit = scheduled_bounds(shift, target_date)
            grace = shift.grace_period_minutes
            early_tol = shift.early_departure_tolerance_minutes
        else:
            sched_entry = datetime.combine(target_date, time(8, 0))
            sched_exit = datetime.combine(target_date, time(17, 0))
            grace, early_tol = 5, 5

        # Descuento de almuerzo: real si hay marcaciones intermedias, si no la penalización del turno
        break_mins = 0
        rec.break_out = None
        rec.break_in = None
        if real_break and first_in < real_break[0] < real_break[1] < last_out:
            rec.break_out, rec.break_in = real_break
            break_mins = max(0, int((real_break[1] - real_break[0]).total_seconds() / 60))
        elif shift and shift.has_break:
            elapsed = (last_out - first_in).total_seconds() / 60
            if elapsed >= (shift.min_minutes_half_day or 240):
                if shift.unmarked_break_penalty_minutes is not None:
                    break_mins = shift.unmarked_break_penalty_minutes
                else:
                    break_mins = shift.break_duration_minutes if shift.break_duration_minutes is not None else 30

        total_elapsed = max(0, int((last_out - first_in).total_seconds() / 60))
        net = max(0, total_elapsed - break_mins)
        rec.first_check_in = first_in
        rec.last_check_out = last_out
        rec.break_minutes = break_mins
        rec.total_worked_minutes = net
        rec.day_type = day_type
        rec.origin_reference = origin_ref

        is_same_day_weekend = isoweekday in (6, 7) and first_in.date() == target_date and last_out.date() == target_date

        planta_shift = shift if is_planta_shift(shift) else None
        if planta_shift is None:
            planta_shift = next((a.shift for a in cls._effective_assignments(db, rec.employee_id, target_date)
                                 if a.shift and a.shift.is_active and is_planta_shift(a.shift)), None)
        has_planta = planta_shift is not None

        gen_100 = bool(getattr(employee, "generates_holiday_overtime", False)) if employee else False
        generates_ot = bool(shift.generates_overtime) if shift else True
        expected = (shift.expected_work_minutes if shift else 480) or 480
        planta_full_100 = is_same_day_weekend and has_planta and gen_100

        # Atraso y salida anticipada solo cuentan en días laborables programados (no feriados,
        # no días libres y no jornadas de fin de semana pagadas íntegramente al 100%).
        counts_punctuality = is_scheduled_day and not holiday and not planta_full_100
        rec.late_minutes = cls.expected_late_minutes(shift, target_date, first_in, counts_punctuality)
        diff_early = (sched_exit - last_out).total_seconds() / 60
        rec.early_departure_minutes = int(diff_early) if (counts_punctuality and diff_early > early_tol) else 0

        for f in ("regular_minutes", "overtime_25_minutes", "overtime_50_minutes", "overtime_100_minutes",
                  "overtime_day_minutes", "overtime_night_minutes"):
            setattr(rec, f, 0)

        night_exit = (shift is not None and shift_crosses_midnight(shift)) or last_out.hour >= 21 or last_out.hour < 6

        if day_type == "holiday" and gen_100:
            rec.overtime_100_minutes = net
            rec.overtime_day_minutes = net
        elif planta_full_100:
            if planta_shift is not None and (shift is None or shift.id != planta_shift.id):
                rec.shift = planta_shift
                rec.shift_id = planta_shift.id
                shift = planta_shift
            rec.overtime_100_minutes = net
            rec.overtime_day_minutes = net
        elif not generates_ot or net <= expected:
            rec.regular_minutes = net
        else:
            rec.regular_minutes = expected
            extra = net - expected
            if day_type == "holiday":
                rec.overtime_100_minutes = extra
                rec.overtime_night_minutes = extra
            elif day_type == "weekend":
                if isoweekday == 7 or has_planta or night_exit:
                    rec.overtime_100_minutes = extra
                    rec.overtime_night_minutes = extra
                else:
                    rec.overtime_50_minutes = extra
                    rec.overtime_day_minutes = extra
            else:
                # Sobretiempo ordinario. Regla de empresa: se reporta absorbido en la columna Ext 50%.
                rec.overtime_25_minutes = extra
                if night_exit:
                    rec.overtime_night_minutes = extra
                else:
                    rec.overtime_day_minutes = extra

        # Estado y notas
        if day_type == "holiday":
            rec.status = "holiday"
            rec.notes = (f"Laborado en {origin_ref} (100% Horas Feriado)" if gen_100
                         else f"Laborado en {origin_ref} (8h Base + Horas Extras Feriado)")
        elif is_same_day_weekend and has_planta:
            rec.status = "present"
            day_name = DAY_NAMES.get(isoweekday)
            rec.notes = (f"Laborado en Fin de Semana ({day_name}) - Jornada Diurna Planta (100% Horas Extras)" if gen_100
                         else f"Laborado en Fin de Semana ({day_name}) - Jornada Diurna Planta (8h Base + Horas Extras)")
        elif day_type == "weekend":
            rec.status = "present"
            rec.notes = f"Laborado en {origin_ref}"
        elif rec.late_minutes > 0 and rec.early_departure_minutes > 0:
            rec.status = "late"
            rec.notes = f"Atraso ({rec.late_minutes} min) y Salida Anticipada ({rec.early_departure_minutes} min)"
        elif rec.late_minutes > 0:
            rec.status = "late"
            rec.notes = f"Atraso de {rec.late_minutes} min"
        elif rec.early_departure_minutes > 0:
            rec.status = "early_departure"
            rec.notes = f"Salida anticipada de {rec.early_departure_minutes} min"
        else:
            rec.status = "present"
            rec.notes = "Asistencia puntual y completa"

    @staticmethod
    def _zero_metrics(rec: AttendanceProcessed) -> None:
        for f in METRIC_FIELDS:
            setattr(rec, f, 0)

    # ------------------------------------------------------------------
    # Cálculo de un día
    # ------------------------------------------------------------------
    @classmethod
    def process_day(cls, db: Session, employee: Employee, target_date: date, force_recalculate: bool = False,
                    cache: Optional[Dict] = None, commit: bool = True) -> AttendanceProcessed:
        """Calcula y guarda la asistencia de un empleado para un día."""
        with _CALC_LOCK:
            existing = db.query(AttendanceProcessed).filter(
                AttendanceProcessed.employee_id == employee.id,
                AttendanceProcessed.date == target_date
            ).first()

            # Correcciones manuales y períodos de nómina cerrados nunca se sobrescriben automáticamente
            if existing and existing.is_manually_corrected and not force_recalculate:
                return existing
            if existing and cls.is_period_closed(db, target_date):
                return existing

            res = cls.resolve_day(db, employee, target_date, cache)
            shift = res.shift
            punches = res.punches

            if not existing:
                existing = AttendanceProcessed(employee_id=employee.id, date=target_date)
                db.add(existing)
            existing.shift_id = shift.id if shift else None
            existing.shift = shift
            existing.is_manually_corrected = False

            leave = cls.get_active_leave(db, employee.id, target_date)
            holiday = cls.is_holiday(db, target_date)
            isoweekday = target_date.isoweekday()
            is_scheduled_day = cls._is_scheduled_day(db, employee.id, shift, res.assignment, target_date)

            def _clear_times():
                existing.first_check_in = None
                existing.last_check_out = None
                existing.break_out = None
                existing.break_in = None

            if leave:
                # Un día con permiso aprobado no genera horas normales, extras ni atrasos
                cls._zero_metrics(existing)
                existing.first_check_in = punches[0].timestamp if punches else None
                existing.last_check_out = punches[-1].timestamp if len(punches) > 1 else None
                existing.break_out = None
                existing.break_in = None
                existing.status = "leave"
                existing.day_type = "holiday" if holiday else "regular"
                existing.origin_reference = f"Permiso: {leave.leave_type}"
                existing.notes = f"Permiso aprobado: {leave.leave_type}"
                cls._finish(db, commit)
                return existing

            if not shift:
                cls._zero_metrics(existing)
                _clear_times()
                existing.status = "rest_day"
                existing.day_type = "regular"
                existing.origin_reference = "Sin turno"
                existing.notes = "Sin turno configurado"
                cls._finish(db, commit)
                return existing

            # CASO 1: sin marcaciones
            if not punches:
                cls._zero_metrics(existing)
                _clear_times()
                if holiday:
                    existing.status = "holiday"
                    existing.notes = f"Feriado: {holiday.name}"
                    existing.day_type = "holiday"
                    existing.origin_reference = f"Feriado: {holiday.name}"
                elif res.carried_from_previous_night:
                    existing.status = "rest_day"
                    existing.notes = "Descanso post-turno nocturno"
                    existing.day_type = "regular"
                    existing.origin_reference = "Día Regular"
                elif not is_scheduled_day:
                    existing.status = "rest_day"
                    existing.notes = "Día libre programado"
                    existing.day_type = "weekend" if isoweekday in (6, 7) else "regular"
                    existing.origin_reference = (f"Fin de Semana ({DAY_NAMES[isoweekday]})"
                                                 if isoweekday in (6, 7) else "Descanso Programado")
                else:
                    existing.status = "absent"
                    existing.notes = "Ausencia injustificada (Sin registros de entrada ni salida)"
                    existing.day_type = "regular"
                    existing.origin_reference = "Día Regular"
                cls._finish(db, commit)
                return existing

            first_in = punches[0].timestamp
            last_out = punches[-1].timestamp

            # Jornada todavía en curso (hoy, antes de cerrar su ventana): no se juzga como incompleta
            # ni como salida anticipada; se recalcula sola en los siguientes ciclos.
            sched_entry, sched_exit = scheduled_bounds(shift, target_date)
            now = get_ecuador_now()
            if now < sched_exit + WINDOW_AFTER_EXIT and now.date() - timedelta(days=1) <= target_date <= now.date() \
                    and (len(punches) == 1 or last_out < sched_exit):
                cls._zero_metrics(existing)
                _clear_times()
                existing.first_check_in = first_in
                day_type, origin_ref = cls._classify_day(holiday, isoweekday, is_scheduled_day)
                existing.day_type = day_type
                existing.origin_reference = origin_ref
                existing.late_minutes = cls.expected_late_minutes(
                    shift, target_date, first_in, is_scheduled_day and not holiday)
                existing.status = "in_progress"
                existing.notes = f"Jornada en curso (última marcación {last_out:%H:%M})"
                cls._finish(db, commit)
                return existing

            # CASO 2: una sola marcación, o doble marcación inmediata -> jornada incompleta
            if len(punches) == 1 or (last_out - first_in).total_seconds() / 60 < MIN_CHECKOUT_INTERVAL_MINUTES:
                cls._zero_metrics(existing)
                _clear_times()
                existing.first_check_in = first_in
                day_type, origin_ref = cls._classify_day(holiday, isoweekday, is_scheduled_day)
                existing.day_type = day_type
                existing.origin_reference = origin_ref
                existing.late_minutes = cls.expected_late_minutes(
                    shift, target_date, first_in, is_scheduled_day and not holiday)
                existing.status = "missing_punch"
                existing.notes = ("Incompleto: Registró entrada pero falta la salida (o viceversa)" if len(punches) == 1
                                  else "Incompleto: Registró entrada pero falta la salida (doble marcación inmediata detectada)")
                cls._finish(db, commit)
                return existing

            # CASO 3: jornada evaluable
            real_break = (punches[1].timestamp, punches[2].timestamp) if len(punches) >= 4 else None
            cls._apply_metrics(db, existing, employee, shift, res.assignment, first_in, last_out, real_break)
            cls._finish(db, commit)
            return existing

    @staticmethod
    def _finish(db: Session, commit: bool) -> None:
        if commit:
            db.commit()
        else:
            db.flush()

    # ------------------------------------------------------------------
    # Rangos y recálculos
    # ------------------------------------------------------------------
    @classmethod
    def calculate_range(cls, db: Session, start_date: date, end_date: date, employee_id: Optional[int] = None,
                        department_id: Optional[int] = None, force_recalculate: bool = False) -> Dict[str, Any]:
        """
        Calcula la asistencia del rango para empleados activos. Respeta correcciones manuales
        (salvo force_recalculate=True) y nunca modifica períodos de nómina cerrados.
        """
        query = db.query(Employee).filter(Employee.is_active == True)
        if employee_id:
            query = query.filter(Employee.id == employee_id)
        if department_id:
            query = query.filter(Employee.department_id == department_id)

        employees = query.order_by(Employee.last_name.asc(), Employee.first_name.asc()).all()
        total_days = 0
        errors = 0

        with _CALC_LOCK:
            for emp in employees:
                cache: Dict = {}
                try:
                    # Una jornada nocturna del día anterior al rango puede cerrarse con marcaciones
                    # de hoy (ej. 30-nov 20:00 -> 1-dic 08:00): se completa si quedó incompleta.
                    prev_day = start_date - timedelta(days=1)
                    prev_rec = db.query(AttendanceProcessed).filter(
                        AttendanceProcessed.employee_id == emp.id,
                        AttendanceProcessed.date == prev_day
                    ).first()
                    if prev_rec and prev_rec.status == "missing_punch" and not prev_rec.is_manually_corrected \
                            and prev_rec.shift and shift_crosses_midnight(prev_rec.shift):
                        cls.process_day(db, emp, prev_day, cache=cache, commit=False)

                    curr = start_date
                    while curr <= end_date:
                        cls.process_day(db, emp, curr, force_recalculate=force_recalculate, cache=cache, commit=False)
                        total_days += 1
                        curr += timedelta(days=1)
                    db.commit()
                except IntegrityError as e:
                    db.rollback()
                    errors += 1
                    logger.warning(f"Conflicto al calcular empleado {emp.id}; se reintentará en el próximo ciclo: {e.orig}")
                except Exception as e:
                    db.rollback()
                    errors += 1
                    logger.error(f"Error al calcular asistencia del empleado {emp.id}: {e}")

        return {
            "employees_count": len(employees),
            "start_date": str(start_date),
            "end_date": str(end_date),
            "days_processed": total_days,
            "errors": errors,
            "message": f"Cálculo completado: {len(employees)} empleados evaluados entre {start_date} y {end_date}."
        }

    @classmethod
    def calculate_for_punches(cls, db: Session, pins_dates: Dict[str, set]) -> int:
        """
        Recalcula solo los empleados y días afectados por marcaciones nuevas. Para cada fecha
        también recalcula el día anterior (la marcación puede cerrar una jornada nocturna).
        """
        if not pins_dates:
            return 0
        employees = db.query(Employee).filter(
            Employee.is_active == True,
            Employee.biometric_pin.in_(list(pins_dates.keys()))
        ).all()
        count = 0
        with _CALC_LOCK:
            for emp in employees:
                days = set()
                for d in pins_dates.get(emp.biometric_pin, set()):
                    days.add(d)
                    days.add(d - timedelta(days=1))
                cache: Dict = {}
                try:
                    for d in sorted(days):
                        cls.process_day(db, emp, d, cache=cache, commit=False)
                        count += 1
                    db.commit()
                except Exception as e:
                    db.rollback()
                    logger.warning(f"Aviso al recalcular marcaciones nuevas del empleado {emp.id}: {e}")
        return count

    @classmethod
    def _recalculate_records(cls, db: Session, records: List[AttendanceProcessed]) -> int:
        count = 0
        cache: Dict = {}
        with _CALC_LOCK:
            for r in sorted(records, key=lambda x: (x.employee_id, x.date)):
                if r.employee and r.employee.is_active:
                    cls.process_day(db, r.employee, r.date, force_recalculate=False, cache=cache, commit=False)
                    count += 1
            db.commit()
        return count

    @classmethod
    def recalculate_for_shift(cls, db: Session, shift_id: int, from_date: Optional[date] = None) -> int:
        query = db.query(AttendanceProcessed).filter(
            AttendanceProcessed.shift_id == shift_id,
            AttendanceProcessed.is_manually_corrected == False
        )
        if from_date:
            query = query.filter(AttendanceProcessed.date >= from_date)
        count = cls._recalculate_records(db, query.all())
        logger.info(f"Recalculados {count} registros de asistencia para el turno ID {shift_id}.")
        return count

    @classmethod
    def recalculate_for_employee(cls, db: Session, employee_id: int, from_date: Optional[date] = None,
                                 to_date: Optional[date] = None) -> int:
        query = db.query(AttendanceProcessed).filter(
            AttendanceProcessed.employee_id == employee_id,
            AttendanceProcessed.is_manually_corrected == False
        )
        if from_date:
            query = query.filter(AttendanceProcessed.date >= from_date)
        if to_date:
            query = query.filter(AttendanceProcessed.date <= to_date)
        count = cls._recalculate_records(db, query.all())
        logger.info(f"Recalculados {count} registros de asistencia para el colaborador ID {employee_id}.")
        return count

    @classmethod
    def sync_range_calculations_if_needed(cls, db: Session, start_date: date, end_date: date,
                                          employee_id: Optional[int] = None, department_id: Optional[int] = None) -> int:
        """
        Antes de mostrar un reporte, corrige registros desactualizados (turno distinto al vigente o
        atraso calculado con un horario anterior). Usa exactamente las mismas reglas que el motor,
        de modo que un registro correcto nunca se vuelve a recalcular, y no toca correcciones
        manuales ni períodos cerrados.
        """
        query = db.query(AttendanceProcessed).join(Employee).filter(
            Employee.is_active == True,
            AttendanceProcessed.date >= start_date,
            AttendanceProcessed.date <= end_date,
            AttendanceProcessed.is_manually_corrected == False
        )
        if employee_id:
            query = query.filter(AttendanceProcessed.employee_id == employee_id)
        if department_id:
            query = query.filter(Employee.department_id == department_id)

        closed = db.query(PayrollPeriod).filter(
            PayrollPeriod.start_date <= end_date, PayrollPeriod.end_date >= start_date
        ).all()

        def _closed(d: date) -> bool:
            return any(p.start_date <= d <= p.end_date for p in closed)

        records = query.all()
        if not records:
            return 0

        # Marcaciones crudas del rango (y el día siguiente, por las jornadas nocturnas) en una sola consulta
        emp_rows = {r.employee_id: r.employee for r in records}
        pins = {e.biometric_pin: e.id for e in emp_rows.values() if e}
        raw_q = db.query(AttendanceRaw.employee_id, AttendanceRaw.user_pin, AttendanceRaw.timestamp).filter(
            or_(AttendanceRaw.employee_id.in_(list(emp_rows.keys())), AttendanceRaw.user_pin.in_(list(pins.keys()))),
            AttendanceRaw.timestamp >= datetime.combine(start_date, time(0, 0)),
            AttendanceRaw.timestamp <= datetime.combine(end_date + timedelta(days=1), time(23, 59, 59))
        ).all()
        punches_by_emp: Dict[int, List[datetime]] = {}
        for emp_id, pin, ts in raw_q:
            owner = emp_id if emp_id in emp_rows else pins.get(pin)
            if owner is not None:
                punches_by_emp.setdefault(owner, []).append(ts)

        def _has_unused_punches(r: AttendanceProcessed) -> bool:
            """True si hay marcaciones del día que el registro guardado no incluye (cálculo desactualizado)."""
            ts_list = punches_by_emp.get(r.employee_id, [])
            if not ts_list:
                return False
            day_start = datetime.combine(r.date, time(0, 0))
            day_end = datetime.combine(r.date, time(23, 59, 59))
            if not r.first_check_in:
                # Ausente con marcaciones en el día: debe recalcularse (las jornadas post-nocturnas no cuentan)
                return r.status == "absent" and any(day_start <= t <= day_end for t in ts_list)
            if r.last_check_out:
                threshold = r.last_check_out + timedelta(seconds=DEBOUNCE_SECONDS)
            else:  # una sola marcación: una segunda dentro de 15 min se trata como doble toque
                threshold = r.first_check_in + timedelta(minutes=MIN_CHECKOUT_INTERVAL_MINUTES)
            if r.shift:
                _, sched_exit = scheduled_bounds(r.shift, r.date)
                window_end = sched_exit + WINDOW_AFTER_EXIT
                if not shift_crosses_midnight(r.shift):
                    window_end = min(window_end, day_end)
            else:
                window_end = day_end
            return any(threshold <= t <= window_end for t in ts_list)

        stale = []
        for r in records:
            if _closed(r.date):
                continue
            if _has_unused_punches(r):
                stale.append(r)
                continue
            if not r.first_check_in:
                continue
            last_same_day = r.last_check_out if (r.last_check_out and r.last_check_out.date() == r.date) else None
            expected_shift, assignment = cls._select_shift(db, r.employee_id, r.date, r.first_check_in, last_same_day)
            if not expected_shift:
                continue
            if r.shift_id != expected_shift.id:
                # El ajuste de Planta en fin de semana puede fijar otro turno de forma legítima
                if not (r.shift and is_planta_shift(r.shift) and r.date.isoweekday() in (6, 7)):
                    stale.append(r)
                    continue
            shift = r.shift or expected_shift
            holiday = cls.is_holiday(db, r.date)
            is_scheduled = cls._is_scheduled_day(db, r.employee_id, shift, None, r.date)
            gen_100 = bool(getattr(r.employee, "generates_holiday_overtime", False))
            planta_full_100 = (r.date.isoweekday() in (6, 7) and is_planta_shift(shift) and gen_100
                               and r.last_check_out is not None and r.last_check_out.date() == r.date)
            counts = is_scheduled and not holiday and not planta_full_100
            if cls.expected_late_minutes(shift, r.date, r.first_check_in, counts) != (r.late_minutes or 0):
                stale.append(r)

        if not stale:
            return 0
        count = cls._recalculate_records(db, stale)
        logger.info(f"Sincronización previa al reporte: {count} registros desactualizados recalculados.")
        return count

    # ------------------------------------------------------------------
    # Corrección manual
    # ------------------------------------------------------------------
    @classmethod
    def apply_manual_punch_correction(cls, db: Session, record: AttendanceProcessed,
                                      new_check_in: Optional[datetime] = None,
                                      new_check_out: Optional[datetime] = None,
                                      reason: str = "") -> AttendanceProcessed:
        """
        Aplica una corrección manual de entrada/salida y recalcula la jornada con las mismas
        reglas que el cálculo automático. Soporta turnos que cruzan la medianoche.
        """
        if cls.is_period_closed(db, record.date):
            raise ValueError("El período de nómina de esta fecha está cerrado. Reábrelo para poder corregir.")

        if new_check_in is not None:
            record.first_check_in = new_check_in
        if new_check_out is not None:
            record.last_check_out = new_check_out

        if record.first_check_in and record.last_check_out and record.last_check_out <= record.first_check_in:
            raise ValueError("La hora de salida debe ser posterior a la hora de entrada.")
        for dt in (record.first_check_in, record.last_check_out):
            if dt and not (record.date - timedelta(days=1) <= dt.date() <= record.date + timedelta(days=1)):
                raise ValueError("Las marcaciones corregidas deben estar dentro de un día de la fecha de la jornada.")

        shift = record.shift
        assignment = None
        if not shift and record.employee_id:
            last_same = record.last_check_out if (record.last_check_out and record.last_check_out.date() == record.date) else None
            shift, assignment = cls._select_shift(db, record.employee_id, record.date, record.first_check_in, last_same)
            record.shift_id = shift.id if shift else None
            record.shift = shift

        note = f"Corregido manualmente: {reason}" if reason else "Corregido manualmente por supervisor"

        if not record.first_check_in or not record.last_check_out:
            cls._zero_metrics(record)
            record.status = "missing_punch"
            if record.first_check_in and shift:
                holiday = cls.is_holiday(db, record.date)
                is_sched = cls._is_scheduled_day(db, record.employee_id, shift, assignment, record.date)
                record.late_minutes = cls.expected_late_minutes(shift, record.date, record.first_check_in,
                                                                is_sched and not holiday)
            record.is_manually_corrected = True
            record.notes = note
            return record

        real_break = None
        if record.break_out and record.break_in:
            real_break = (record.break_out, record.break_in)

        employee = record.employee or (db.query(Employee).filter(Employee.id == record.employee_id).first()
                                       if record.employee_id else None)
        cls._apply_metrics(db, record, employee, shift, assignment,
                           record.first_check_in, record.last_check_out, real_break)
        record.is_manually_corrected = True
        record.notes = note
        return record
