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


_CTX = threading.local()


class CalcContext:
    """
    Datos precargados para calcular muchos empleados/días con pocas consultas:
    asignaciones, feriados, permisos, períodos cerrados, marcaciones y registros existentes.
    """
    def __init__(self, db: Session, employees: List[Employee], start: date, end: date):
        from sqlalchemy.orm import joinedload
        emp_ids = [e.id for e in employees]
        pin_to_emp = {e.biometric_pin: e.id for e in employees}
        self.emp_ids = set(emp_ids)
        self.p_start = datetime.combine(start - timedelta(days=MAX_NIGHT_CHAIN_DAYS + 1), time(0, 0))
        self.p_end = datetime.combine(end + timedelta(days=2), time(23, 59, 59))
        self.r_start = start - timedelta(days=MAX_NIGHT_CHAIN_DAYS + 1)
        self.r_end = end

        self.assignments: Dict[int, List[EmployeeShift]] = {i: [] for i in emp_ids}
        self.punches: Dict[int, List[AttendanceRaw]] = {i: [] for i in emp_ids}
        self.leaves: Dict[int, List[Leave]] = {i: [] for i in emp_ids}
        self.records: Dict[Tuple[int, date], AttendanceProcessed] = {}
        if not emp_ids:
            self.holidays_exact, self.holidays_recurring, self.periods = {}, {}, []
            self.default_shift_loaded, self.default_shift = False, None
            return

        for a in db.query(EmployeeShift).options(joinedload(EmployeeShift.shift)).filter(
                EmployeeShift.employee_id.in_(emp_ids), EmployeeShift.is_active == True
        ).order_by(EmployeeShift.id.asc()).all():
            self.assignments[a.employee_id].append(a)

        for p in db.query(AttendanceRaw).filter(
            or_(AttendanceRaw.employee_id.in_(emp_ids), AttendanceRaw.user_pin.in_(list(pin_to_emp.keys()))),
            AttendanceRaw.timestamp >= self.p_start,
            AttendanceRaw.timestamp <= self.p_end
        ).order_by(AttendanceRaw.timestamp.asc(), AttendanceRaw.id.asc()).all():
            # Misma regla que la consulta directa: la marcación es del empleado al que está vinculada;
            # el PIN solo decide cuando la marcación aún no tiene empleado (p. ej. llegó antes del alta).
            if p.employee_id is not None:
                owner = p.employee_id if p.employee_id in self.emp_ids else None
            else:
                owner = pin_to_emp.get(p.user_pin)
            if owner is not None:
                self.punches[owner].append(p)

        for l in db.query(Leave).filter(
            Leave.employee_id.in_(emp_ids), Leave.status == "approved",
            Leave.start_date <= end, Leave.end_date >= self.r_start
        ).all():
            self.leaves[l.employee_id].append(l)

        for r in db.query(AttendanceProcessed).filter(
            AttendanceProcessed.employee_id.in_(emp_ids),
            AttendanceProcessed.date >= self.r_start,
            AttendanceProcessed.date <= end + timedelta(days=1)
        ).all():
            self.records[(r.employee_id, r.date)] = r

        self.holidays_exact = {}
        self.holidays_recurring = {}
        for h in db.query(Holiday).all():
            self.holidays_exact[h.date] = h
            if h.is_recurring:
                self.holidays_recurring.setdefault((h.date.month, h.date.day), h)
        self.periods = db.query(PayrollPeriod).all()
        self.default_shift_loaded = False
        self.default_shift = None

    def covers_punches(self, employee_id: int, start: datetime, end: datetime) -> bool:
        return employee_id in self.emp_ids and start >= self.p_start and end <= self.p_end

    def covers_record(self, employee_id: int, d: date) -> bool:
        return employee_id in self.emp_ids and self.r_start <= d <= self.r_end + timedelta(days=1)


def _ctx() -> Optional[CalcContext]:
    return getattr(_CTX, "c", None)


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
        c = _ctx()
        if c is not None and employee_id in c.emp_ids:
            return [a for a in c.assignments.get(employee_id, [])
                    if a.effective_from <= target_date and (a.effective_to is None or a.effective_to >= target_date)]
        return db.query(EmployeeShift).filter(
            EmployeeShift.employee_id == employee_id,
            EmployeeShift.is_active == True,
            EmployeeShift.effective_from <= target_date,
            or_(EmployeeShift.effective_to.is_(None), EmployeeShift.effective_to >= target_date)
        ).order_by(EmployeeShift.id.asc()).all()

    @classmethod
    def _default_shift(cls, db: Session) -> Optional[Shift]:
        c = _ctx()
        if c is not None:
            if not c.default_shift_loaded:
                c.default_shift_loaded = True
                c.default_shift = cls._load_default_shift(db)
            return c.default_shift
        return cls._load_default_shift(db)

    @classmethod
    def _load_default_shift(cls, db: Session) -> Optional[Shift]:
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
        c = _ctx()
        if c is not None:
            return any(p.start_date <= target_date <= p.end_date for p in c.periods)
        return db.query(PayrollPeriod.id).filter(
            PayrollPeriod.start_date <= target_date,
            PayrollPeriod.end_date >= target_date
        ).first() is not None

    @classmethod
    def get_active_leave(cls, db: Session, employee_id: int, target_date: date) -> Optional[Leave]:
        c = _ctx()
        if c is not None and employee_id in c.emp_ids:
            return next((l for l in c.leaves.get(employee_id, [])
                         if l.start_date <= target_date <= l.end_date), None)
        return db.query(Leave).filter(
            Leave.employee_id == employee_id,
            Leave.status == "approved",
            Leave.start_date <= target_date,
            Leave.end_date >= target_date
        ).first()

    @classmethod
    def is_holiday(cls, db: Session, target_date: date) -> Optional[Holiday]:
        c = _ctx()
        if c is not None:
            return c.holidays_exact.get(target_date) or c.holidays_recurring.get((target_date.month, target_date.day))
        exact = db.query(Holiday).filter(Holiday.date == target_date).first()
        if exact:
            return exact
        return db.query(Holiday).filter(
            Holiday.is_recurring == True,
            extract('month', Holiday.date) == target_date.month,
            extract('day', Holiday.date) == target_date.day
        ).first()

    @classmethod
    def _get_record(cls, db: Session, employee_id: int, d: date) -> Optional[AttendanceProcessed]:
        c = _ctx()
        if c is not None and c.covers_record(employee_id, d):
            return c.records.get((employee_id, d))
        return db.query(AttendanceProcessed).filter(
            AttendanceProcessed.employee_id == employee_id,
            AttendanceProcessed.date == d
        ).first()

    @classmethod
    def _punches_between(cls, db: Session, employee: Employee, start: datetime, end: datetime) -> List[AttendanceRaw]:
        c = _ctx()
        if c is not None and c.covers_punches(employee.id, start, end):
            return [p for p in c.punches.get(employee.id, []) if start <= p.timestamp <= end]
        return db.query(AttendanceRaw).filter(
            or_(AttendanceRaw.employee_id == employee.id,
                and_(AttendanceRaw.employee_id.is_(None), AttendanceRaw.user_pin == employee.biometric_pin)),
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

        prev_record = cls._get_record(db, employee.id, prev_date)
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
        # Solo sábado, domingo y feriado tienen recargo especial. Un día libre entre semana que se
        # trabaja se calcula como día normal.
        if holiday:
            return "holiday", f"Feriado: {holiday.name}"
        if isoweekday in (6, 7):
            return "weekend", f"Fin de Semana ({DAY_NAMES[isoweekday]})"
        if not is_scheduled_day:
            return "regular", "Día libre trabajado"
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

        gen_100 = bool(getattr(employee, "generates_holiday_overtime", False)) if employee else False
        generates_ot = bool(shift.generates_overtime) if shift else True
        expected = (shift.expected_work_minutes if shift else 480) or 480
        special_day = day_type in ("holiday", "weekend")   # sábado, domingo o feriado (por fecha de entrada)
        all_hours_100 = special_day and gen_100

        # Atraso y salida anticipada solo en días laborables programados que no son feriado,
        # y nunca cuando todas las horas del día se pagan al 100%.
        counts_punctuality = is_scheduled_day and not holiday and not all_hours_100
        rec.late_minutes = cls.expected_late_minutes(shift, target_date, first_in, counts_punctuality)
        diff_early = (sched_exit - last_out).total_seconds() / 60
        rec.early_departure_minutes = int(diff_early) if (counts_punctuality and diff_early > early_tol) else 0

        for f in ("regular_minutes", "overtime_25_minutes", "overtime_50_minutes", "overtime_100_minutes",
                  "overtime_day_minutes", "overtime_night_minutes"):
            setattr(rec, f, 0)

        night_exit = (shift is not None and shift_crosses_midnight(shift)) or last_out.hour >= 21 or last_out.hour < 6

        if all_hours_100:
            # "Genera Horas Extras al 100% en Feriados y Fines de Semana" activado:
            # todas las horas trabajadas el sábado, domingo o feriado van al 100%.
            rec.overtime_100_minutes = net
            rec.overtime_day_minutes = net
        elif special_day:
            # Desactivado: 8 h normales y el excedente se reporta en la columna Ext 50%.
            if generates_ot and net > expected:
                rec.regular_minutes = expected
                rec.overtime_50_minutes = net - expected
                rec.overtime_night_minutes = net - expected
            else:
                rec.regular_minutes = net
        elif not generates_ot or net <= expected:
            rec.regular_minutes = net
        else:
            # Lunes a viernes (con o sin la casilla): 8 h normales y el excedente a Ext 50%.
            rec.regular_minutes = expected
            extra = net - expected
            rec.overtime_25_minutes = extra
            if night_exit:
                rec.overtime_night_minutes = extra
            else:
                rec.overtime_day_minutes = extra

        # Estado y notas
        if day_type == "holiday":
            rec.status = "holiday"
            rec.notes = (f"Laborado en {origin_ref} (100% Horas Feriado)" if gen_100
                         else f"Laborado en {origin_ref} (8h Base + excedente en Ext 50%)")
        elif day_type == "weekend":
            rec.status = "present"
            rec.notes = (f"Laborado en {origin_ref} (100% Horas Extras)" if gen_100
                         else f"Laborado en {origin_ref} (8h Base + excedente en Ext 50%)")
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
            existing = cls._get_record(db, employee.id, target_date)

            # Períodos de nómina cerrados nunca se modifican
            if existing and cls.is_period_closed(db, target_date):
                return existing
            # Jornada corregida a mano: se conservan sus horas corregidas y se recalcula el resto
            # (horas extra, feriado, fin de semana, casilla 100%) con la configuración actual.
            if existing and existing.is_manually_corrected and not force_recalculate:
                cls._refresh_corrected_record(db, employee, existing)
                cls._finish(db, commit)
                return existing

            res = cls.resolve_day(db, employee, target_date, cache)
            shift = res.shift
            punches = res.punches

            if not existing:
                existing = AttendanceProcessed(employee_id=employee.id, date=target_date)
                db.add(existing)
                c = _ctx()
                if c is not None:
                    c.records[(employee.id, target_date)] = existing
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

    @classmethod
    def _refresh_corrected_record(cls, db: Session, employee: Employee, rec: AttendanceProcessed) -> None:
        """
        Una jornada completada a mano (corrección de entrada y/o salida) se recalcula con sus horas
        corregidas, para que reflejen cambios posteriores del perfil, turno o feriados. Si el
        supervisor ajustó directamente minutos o el estado, el registro queda tal cual.
        """
        from app.models.attendance_record import AttendanceCorrection
        fields = {f for (f,) in db.query(AttendanceCorrection.field_changed)
                  .filter(AttendanceCorrection.attendance_processed_id == rec.id).all()} if rec.id else set()
        punch_fields = {"first_check_in", "last_check_out", "both"}
        if not fields or (fields - punch_fields):
            return
        if not rec.first_check_in or not rec.last_check_out:
            return
        shift = rec.shift
        assignment = None
        if shift is None:
            last_same = rec.last_check_out if rec.last_check_out.date() == rec.date else None
            shift, assignment = cls._select_shift(db, rec.employee_id, rec.date, rec.first_check_in, last_same)
            rec.shift_id = shift.id if shift else None
            rec.shift = shift
        notes = rec.notes
        real_break = (rec.break_out, rec.break_in) if rec.break_out and rec.break_in else None
        cls._apply_metrics(db, rec, employee, shift, assignment, rec.first_check_in, rec.last_check_out, real_break)
        rec.notes = notes
        rec.is_manually_corrected = True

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
            _CTX.c = CalcContext(db, employees, start_date, end_date)
            try:
                errors, total_days = cls._calculate_employees(db, employees, start_date, end_date, force_recalculate)
            finally:
                _CTX.c = None

        return {
            "employees_count": len(employees),
            "start_date": str(start_date),
            "end_date": str(end_date),
            "days_processed": total_days,
            "errors": errors,
            "message": f"Cálculo completado: {len(employees)} empleados evaluados entre {start_date} y {end_date}."
        }

    @classmethod
    def _calculate_employees(cls, db: Session, employees: List[Employee], start_date: date, end_date: date,
                             force_recalculate: bool) -> Tuple[int, int]:
        total_days = 0
        errors = 0
        # Un punto de guardado por empleado: un error aísla solo a ese empleado y, a diferencia de un
        # commit por empleado, no invalida los datos precargados del resto.
        for emp in employees:
            cache: Dict = {}
            try:
                with db.begin_nested():
                    # Una jornada nocturna del día anterior al rango puede cerrarse con marcaciones
                    # de hoy (ej. 30-nov 20:00 -> 1-dic 08:00): se completa si quedó incompleta.
                    prev_day = start_date - timedelta(days=1)
                    prev_rec = cls._get_record(db, emp.id, prev_day)
                    if prev_rec and prev_rec.status == "missing_punch" and not prev_rec.is_manually_corrected \
                            and prev_rec.shift and shift_crosses_midnight(prev_rec.shift):
                        cls.process_day(db, emp, prev_day, cache=cache, commit=False)

                    curr = start_date
                    days = 0
                    while curr <= end_date:
                        cls.process_day(db, emp, curr, force_recalculate=force_recalculate, cache=cache, commit=False)
                        days += 1
                        curr += timedelta(days=1)
                total_days += days
            except Exception as e:
                errors += 1
                c = _ctx()
                if c is not None:
                    c.emp_ids.discard(emp.id)
                logger.warning(f"No se pudo calcular la asistencia del empleado {emp.id}; se reintentará: {e}")
        db.commit()
        return errors, total_days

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
        """Recalcula todas las jornadas del empleado en el rango (por defecto, mes anterior y actual)."""
        today = get_ecuador_now().date()
        end = min(to_date or today, today)
        start = from_date or (today.replace(day=1) - timedelta(days=1)).replace(day=1)
        if start > end:
            return 0
        res = cls.calculate_range(db, start, end, employee_id=employee_id)
        logger.info(f"Recalculadas {res['days_processed']} jornadas del colaborador ID {employee_id} ({start} a {end}).")
        return res["days_processed"]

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
            owner = (emp_id if emp_id in emp_rows else None) if emp_id is not None else pins.get(pin)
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
            all_hours_100 = gen_100 and (holiday is not None or r.date.isoweekday() in (6, 7))
            counts = is_scheduled and not holiday and not all_hours_100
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
