import pytest
from datetime import datetime, date, time
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models.employee import Employee
from app.models.shift import Shift, EmployeeShift
from app.models.attendance_raw import AttendanceRaw
from app.models.attendance_record import AttendanceProcessed
from app.services.attendance_engine import AttendanceCalculationEngine
from app.services.report_generator import ReportGeneratorService

@pytest.fixture
def shift_test_db():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool
    )
    Base.metadata.create_all(bind=engine)
    TestingSession = sessionmaker(bind=engine)
    db = TestingSession()

    # Turno 08:30 a 17:30 con 5 min de gracia
    shift = Shift(
        id=1,
        code="OFICINA_REGULAR",
        name="Jornada Diurna Oficina",
        shift_type="fixed",
        entry_time=time(8, 30),
        exit_time=time(17, 30),
        grace_period_minutes=5,
        early_departure_tolerance_minutes=5,
        has_break=True,
        break_duration_minutes=60,
        expected_work_minutes=480,
        is_overnight=False,
        is_active=True
    )
    db.add(shift)

    # Empleada Shirley Viviana
    emp = Employee(
        id=69,
        employee_code="EMP-0052",
        biometric_pin="52",
        first_name="SHIRLEY VIVIANA",
        last_name="ECHEVERRIA MACIAS",
        is_active=True
    )
    db.add(emp)
    db.commit()

    yield db
    db.close()

def test_punch_at_0829_is_punctual_against_0830_shift(shift_test_db):
    db = shift_test_db
    emp = db.query(Employee).filter(Employee.id == 69).first()

    # Caso 1: Entrada 08:29:59 (1 segundo antes de las 08:30)
    punch_date = date(2026, 8, 19)
    p_in = AttendanceRaw(
        employee_id=emp.id,
        user_pin=emp.biometric_pin,
        timestamp=datetime(2026, 8, 19, 8, 29, 59),
        punch_state=0
    )
    p_out = AttendanceRaw(
        employee_id=emp.id,
        user_pin=emp.biometric_pin,
        timestamp=datetime(2026, 8, 19, 17, 33, 30),
        punch_state=1
    )
    db.add_all([p_in, p_out])
    db.commit()

    res = AttendanceCalculationEngine.process_day(db, emp, punch_date, force_recalculate=True)
    assert res.late_minutes == 0
    assert res.status == "present"

def test_punch_within_grace_period(shift_test_db):
    db = shift_test_db
    emp = db.query(Employee).filter(Employee.id == 69).first()

    # Caso 2: Entrada 08:34:55 (dentro de los 5 min de gracia de las 08:30)
    punch_date = date(2026, 8, 20)
    p_in = AttendanceRaw(
        employee_id=emp.id,
        user_pin=emp.biometric_pin,
        timestamp=datetime(2026, 8, 20, 8, 34, 55),
        punch_state=0
    )
    p_out = AttendanceRaw(
        employee_id=emp.id,
        user_pin=emp.biometric_pin,
        timestamp=datetime(2026, 8, 20, 17, 33, 29),
        punch_state=1
    )
    db.add_all([p_in, p_out])
    db.commit()

    res = AttendanceCalculationEngine.process_day(db, emp, punch_date, force_recalculate=True)
    assert res.late_minutes == 0
    assert res.status == "present"

def test_punch_late_exceeding_grace_period(shift_test_db):
    db = shift_test_db
    emp = db.query(Employee).filter(Employee.id == 69).first()

    # Caso 3: Entrada 08:41:23 (11 minutos de atraso respecto a las 08:30)
    punch_date = date(2026, 8, 21)
    p_in = AttendanceRaw(
        employee_id=emp.id,
        user_pin=emp.biometric_pin,
        timestamp=datetime(2026, 8, 21, 8, 41, 23),
        punch_state=0
    )
    p_out = AttendanceRaw(
        employee_id=emp.id,
        user_pin=emp.biometric_pin,
        timestamp=datetime(2026, 8, 21, 17, 35, 5),
        punch_state=1
    )
    db.add_all([p_in, p_out])
    db.commit()

    res = AttendanceCalculationEngine.process_day(db, emp, punch_date, force_recalculate=True)
    assert res.late_minutes == 11
    assert res.status == "late"

def test_report_synchronizes_automatically(shift_test_db):
    db = shift_test_db
    emp = db.query(Employee).filter(Employee.id == 69).first()
    shift = db.query(Shift).filter(Shift.id == 1).first()

    punch_date = date(2026, 8, 19)
    p_in = AttendanceRaw(
        employee_id=emp.id,
        user_pin=emp.biometric_pin,
        timestamp=datetime(2026, 8, 19, 8, 29, 59),
        punch_state=0
    )
    p_out = AttendanceRaw(
        employee_id=emp.id,
        user_pin=emp.biometric_pin,
        timestamp=datetime(2026, 8, 19, 17, 33, 30),
        punch_state=1
    )
    db.add_all([p_in, p_out])
    db.commit()

    # Simular un registro previamente guardado con un atraso antiguo (desincronizado de 29 min)
    stale_record = AttendanceProcessed(
        employee_id=emp.id,
        date=punch_date,
        shift_id=shift.id,
        first_check_in=datetime(2026, 8, 19, 8, 29, 59),
        last_check_out=datetime(2026, 8, 19, 17, 33, 30),
        late_minutes=29, # Desincronizado
        status="late"
    )
    db.add(stale_record)
    db.commit()

    # Al consultar el reporte, debe sincronizarse automáticamente a 0 min y PRESENT
    report_data = ReportGeneratorService.get_report_data(
        db=db,
        report_type="diario",
        start_date=date(2026, 8, 19),
        end_date=date(2026, 8, 19),
        employee_id=emp.id
    )

    row = report_data["rows"][0]
    headers = report_data["headers"]
    late_idx = headers.index("Atraso")
    status_idx = headers.index("Estado")
    assert row[late_idx] == "-" # Atraso 0
    assert row[status_idx] == "PRESENT"

def test_shift_generates_overtime_enabled(shift_test_db):
    """Verifica que si generates_overtime=True en día ordinario, el exceso de 8h se computa al 25%."""
    db = shift_test_db
    shift = db.query(Shift).filter(Shift.id == 1).first()
    shift.generates_overtime = True
    shift.expected_work_minutes = 480 # 8 horas
    db.commit()

    emp = db.query(Employee).filter(Employee.id == 69).first()
    d = date(2026, 8, 20) # Jueves (Día Regular)

    # Entrada 08:30, Salida 19:30 (11 horas brutas - 1 hora almuerzo = 10 horas netas / 600 min)
    p_in = AttendanceRaw(employee_id=emp.id, user_pin=emp.biometric_pin, timestamp=datetime(2026, 8, 20, 8, 30, 0), punch_state=0)
    p_out = AttendanceRaw(employee_id=emp.id, user_pin=emp.biometric_pin, timestamp=datetime(2026, 8, 20, 19, 30, 0), punch_state=1)
    db.add_all([p_in, p_out])
    db.commit()

    record = AttendanceCalculationEngine.process_day(db, emp, d, force_recalculate=True)
    assert record.total_worked_minutes == 600 # 10 horas trabajadas
    assert record.regular_minutes == 480       # 8 horas regulares
    assert record.overtime_25_minutes == 120   # 2 horas extras al 25%
    assert record.overtime_50_minutes == 0
    assert record.overtime_100_minutes == 0
    assert record.origin_reference == "Día Regular"

def test_rotative_shift_12h_regular_day(shift_test_db):
    """Verifica el turno rotativo de 12 horas en día regular: 12h - 30m almuerzo = 11h30 (8h normales + 3h30 al 25%)."""
    db = shift_test_db
    # Crear turno rotativo 20:00 a 08:00
    rot_shift = Shift(
        code="ROT_NOCHE_12H",
        name="Turno Rotativo Noche (20:00 - 08:00)",
        shift_type="night",
        entry_time=time(20, 0),
        exit_time=time(8, 0),
        grace_period_minutes=5,
        early_departure_tolerance_minutes=5,
        has_break=True,
        break_duration_minutes=30,
        unmarked_break_penalty_minutes=30,
        expected_work_minutes=480, # 8 horas normales
        generates_overtime=True,
        is_overnight=True,
        is_active=True
    )
    db.add(rot_shift)
    db.commit()

    emp = db.query(Employee).filter(Employee.id == 69).first()
    # Asignar turno rotativo a Shirley
    emp_shift = EmployeeShift(employee_id=emp.id, shift_id=rot_shift.id, effective_from=date(2026, 8, 1), days_of_week="1,2,3,4,5,6,7", is_active=True)
    db.add(emp_shift)
    db.commit()

    # Martes 25 de Agosto a Miércoles 26 de Agosto (Día Regular)
    d = date(2026, 8, 25)
    p_in = AttendanceRaw(employee_id=emp.id, user_pin=emp.biometric_pin, timestamp=datetime(2026, 8, 25, 20, 0, 0), punch_state=0)
    p_out = AttendanceRaw(employee_id=emp.id, user_pin=emp.biometric_pin, timestamp=datetime(2026, 8, 26, 8, 0, 0), punch_state=1)
    db.add_all([p_in, p_out])
    db.commit()

    record = AttendanceCalculationEngine.process_day(db, emp, d, force_recalculate=True)
    # 12 horas = 720 min - 30 min almuerzo = 690 min netos (11h30)
    assert record.total_worked_minutes == 690
    assert record.regular_minutes == 480       # 8 horas normales
    assert record.overtime_25_minutes == 210   # 3 horas y media al 25% (210 min)
    assert record.overtime_50_minutes == 0
    assert record.overtime_100_minutes == 0
    assert record.origin_reference == "Día Regular"

def test_rotative_shift_weekend_identification(shift_test_db):
    """Verifica que si el turno rotativo se ejecuta en fin de semana, se identifique el origen y aplique sobretiempo al 100%."""
    db = shift_test_db
    rot_shift = db.query(Shift).filter(Shift.code == "ROT_NOCHE_12H").first()
    if not rot_shift:
        rot_shift = Shift(
            code="ROT_NOCHE_12H",
            name="Turno Rotativo Noche (20:00 - 08:00)",
            shift_type="night",
            entry_time=time(20, 0),
            exit_time=time(8, 0),
            grace_period_minutes=5,
            early_departure_tolerance_minutes=5,
            has_break=True,
            break_duration_minutes=30,
            unmarked_break_penalty_minutes=30,
            expected_work_minutes=480,
            generates_overtime=True,
            is_overnight=True,
            is_active=True
        )
        db.add(rot_shift)
        db.commit()

    emp = db.query(Employee).filter(Employee.id == 69).first()
    # Asignar turno rotativo a Shirley
    emp_shift = EmployeeShift(employee_id=emp.id, shift_id=rot_shift.id, effective_from=date(2026, 8, 1), days_of_week="1,2,3,4,5,6,7", is_active=True)
    db.add(emp_shift)
    db.commit()

    # Domingo 23 de Agosto de 2026
    d = date(2026, 8, 23)
    p_in = AttendanceRaw(employee_id=emp.id, user_pin=emp.biometric_pin, timestamp=datetime(2026, 8, 23, 20, 0, 0), punch_state=0)
    p_out = AttendanceRaw(employee_id=emp.id, user_pin=emp.biometric_pin, timestamp=datetime(2026, 8, 24, 8, 0, 0), punch_state=1)
    db.add_all([p_in, p_out])
    db.commit()

    record = AttendanceCalculationEngine.process_day(db, emp, d, force_recalculate=True)
    assert record.total_worked_minutes == 690
    assert record.regular_minutes == 480
    # Casilla 100% desactivada: 8 h normales y el excedente (3h30) se reporta en Ext 50% (v1.0.5)
    assert record.overtime_50_minutes == 210
    assert record.overtime_100_minutes == 0
    assert record.overtime_25_minutes == 0
    assert "Fin de Semana (Domingo)" in record.origin_reference

def test_rotative_shift_holiday_identification(shift_test_db):
    """Verifica que en un feriado oficial, el sobretiempo se compute al 100% y se identifique el nombre del feriado."""
    from app.models.holiday import Holiday
    db = shift_test_db

    # Registrar Feriado del 10 de Agosto
    holiday = Holiday(name="Primer Grito de Independencia", date=date(2026, 8, 10))
    db.add(holiday)
    db.commit()

    rot_shift = Shift(
        code="ROT_NOCHE_12H",
        name="Turno Rotativo Noche (20:00 - 08:00)",
        shift_type="night",
        entry_time=time(20, 0),
        exit_time=time(8, 0),
        grace_period_minutes=5,
        early_departure_tolerance_minutes=5,
        has_break=True,
        break_duration_minutes=30,
        unmarked_break_penalty_minutes=30,
        expected_work_minutes=480,
        generates_overtime=True,
        is_overnight=True,
        is_active=True
    )
    db.add(rot_shift)
    db.commit()

    emp = db.query(Employee).filter(Employee.id == 69).first()
    emp.generates_holiday_overtime = True
    db.commit()
    emp_shift = EmployeeShift(employee_id=emp.id, shift_id=rot_shift.id, effective_from=date(2026, 8, 1), days_of_week="1,2,3,4,5,6,7", is_active=True)
    db.add(emp_shift)
    db.commit()

    d = date(2026, 8, 10)
    p_in = AttendanceRaw(employee_id=emp.id, user_pin=emp.biometric_pin, timestamp=datetime(2026, 8, 10, 20, 0, 0), punch_state=0)
    p_out = AttendanceRaw(employee_id=emp.id, user_pin=emp.biometric_pin, timestamp=datetime(2026, 8, 11, 8, 0, 0), punch_state=1)
    db.add_all([p_in, p_out])
    db.commit()

    record = AttendanceCalculationEngine.process_day(db, emp, d, force_recalculate=True)
    assert record.total_worked_minutes == 690
    assert record.regular_minutes == 0
    assert record.overtime_100_minutes == 690  # 11h30 (690 min) netas al 100% en feriado
    assert record.overtime_25_minutes == 0
    assert "Feriado: Primer Grito de Independencia" in record.origin_reference

def test_shift_generates_overtime_disabled(shift_test_db):
    """Verifica que si generates_overtime=False, NO se calcula sobretiempo y todo el tiempo trabajado va a horas totales."""
    db = shift_test_db
    shift = db.query(Shift).filter(Shift.id == 1).first()
    shift.generates_overtime = False
    shift.expected_work_minutes = 480 # 8 horas
    db.commit()

    emp = db.query(Employee).filter(Employee.id == 69).first()
    d = date(2026, 8, 21)

    # Entrada 08:30, Salida 19:30 (11 horas brutas - 1 hora almuerzo = 10 horas netas / 600 min)
    p_in = AttendanceRaw(employee_id=emp.id, user_pin=emp.biometric_pin, timestamp=datetime(2026, 8, 21, 8, 30, 0), punch_state=0)
    p_out = AttendanceRaw(employee_id=emp.id, user_pin=emp.biometric_pin, timestamp=datetime(2026, 8, 21, 19, 30, 0), punch_state=1)
    db.add_all([p_in, p_out])
    db.commit()

    record = AttendanceCalculationEngine.process_day(db, emp, d, force_recalculate=True)
    assert record.total_worked_minutes == 600 # 10 horas trabajadas
    assert record.regular_minutes == 600       # Todo a tiempo trabajado regular
    assert record.overtime_day_minutes == 0    # 0 sobretiempo
    assert record.overtime_night_minutes == 0  # 0 sobretiempo


def test_jornada_diurna_planta_saturday_100_percent_overtime(shift_test_db):
    """Verifica que si un empleado tiene Jornada Diurna Planta y labora sábado con entrada y salida el mismo día,
    el 100% de las horas trabajadas van a la columna Ext 100% y Horas Normales es 0."""
    db = shift_test_db
    
    # Crear los 3 turnos rotativos como en producción
    planta_shift = Shift(
        id=9,
        code="jornada_diurna_planta",
        name="Jornada Diurna Planta",
        shift_type="fixed",
        entry_time=time(8, 0),
        exit_time=time(16, 30),
        grace_period_minutes=5,
        early_departure_tolerance_minutes=5,
        has_break=True,
        break_duration_minutes=30,
        unmarked_break_penalty_minutes=30,
        expected_work_minutes=480,
        generates_overtime=True,
        is_overnight=False,
        is_active=True
    )
    rot_dia = Shift(
        id=8,
        code="TURNO_DIURNO_12H",
        name="Jornada Diurna Rotativa (08:00 - 20:00)",
        shift_type="fixed",
        entry_time=time(8, 0),
        exit_time=time(20, 0),
        grace_period_minutes=5,
        early_departure_tolerance_minutes=5,
        has_break=True,
        break_duration_minutes=30,
        unmarked_break_penalty_minutes=30,
        expected_work_minutes=480,
        generates_overtime=True,
        is_overnight=False,
        is_active=True
    )
    rot_noche = Shift(
        id=2,
        code="TURNO_NOCTURNO",
        name="Jornada Nocturna Rotativa (20:00 - 08:00)",
        shift_type="night",
        entry_time=time(20, 0),
        exit_time=time(8, 0),
        grace_period_minutes=5,
        early_departure_tolerance_minutes=5,
        has_break=True,
        break_duration_minutes=30,
        unmarked_break_penalty_minutes=30,
        expected_work_minutes=480,
        generates_overtime=True,
        is_overnight=True,
        is_active=True
    )
    db.add_all([planta_shift, rot_dia, rot_noche])
    db.commit()

    emp = db.query(Employee).filter(Employee.id == 69).first()
    emp.generates_holiday_overtime = True
    db.commit()
    # Asignar los 3 turnos al empleado (como en planta)
    for s_id in [2, 8, 9]:
        db.add(EmployeeShift(employee_id=emp.id, shift_id=s_id, effective_from=date(2026, 11, 1), days_of_week="1,2,3,4,5,6,7", is_active=True))
    db.commit()

    # 1. Sábado 2026-11-07: Entrada 08:00, Salida 16:30 (8.5 hrs brutas - 30 min break = 8.0 hrs / 480 min)
    sat_date = date(2026, 11, 7) # Sábado
    assert sat_date.isoweekday() == 6

    p_in = AttendanceRaw(employee_id=emp.id, user_pin=emp.biometric_pin, timestamp=datetime(2026, 11, 7, 8, 0, 0), punch_state=0)
    p_out = AttendanceRaw(employee_id=emp.id, user_pin=emp.biometric_pin, timestamp=datetime(2026, 11, 7, 16, 30, 0), punch_state=1)
    db.add_all([p_in, p_out])
    db.commit()

    rec_sat = AttendanceCalculationEngine.process_day(db, emp, sat_date, force_recalculate=True)
    assert rec_sat.shift.code == "jornada_diurna_planta"
    assert rec_sat.total_worked_minutes == 480
    assert rec_sat.regular_minutes == 0               # Horas normales = 0.0 hrs
    assert rec_sat.overtime_100_minutes == 480         # Todas las horas al 100%
    assert rec_sat.overtime_50_minutes == 0            # 0 al 50%
    assert rec_sat.overtime_25_minutes == 0            # 0 al 25%
    assert rec_sat.status == "present"

    # Verificar reporte diario
    rep = ReportGeneratorService.get_report_data(db, "diario", sat_date, sat_date, employee_id=emp.id)
    headers = rep["headers"]
    row = rep["rows"][0]
    norm_idx = headers.index("Horas Normal")
    ext50_idx = headers.index("Ext 50%")
    ext100_idx = headers.index("Ext 100%")
    feriado_idx = headers.index("Feriado 100%")
    turno_idx = headers.index("Turno")

    assert row[norm_idx] == "0.0 hrs"
    assert row[ext50_idx] == "-"
    # Desde v1.0.4 las horas al 100% de sábado, domingo y feriado van en la columna "Feriado 100%"
    assert row[ext100_idx] == "-"
    assert row[feriado_idx] == "8.0 hrs"
    assert row[turno_idx] == "Jornada Diurna Planta"


def test_jornada_diurna_planta_sunday_100_percent_overtime(shift_test_db):
    """Verifica que si un empleado tiene Jornada Diurna Planta y labora domingo con entrada y salida el mismo día,
    el 100% de las horas trabajadas van a la columna Ext 100% y Horas Normales es 0."""
    db = shift_test_db
    
    planta_shift = db.query(Shift).filter(Shift.code == "jornada_diurna_planta").first()
    if not planta_shift:
        planta_shift = Shift(
            id=9,
            code="jornada_diurna_planta",
            name="Jornada Diurna Planta",
            shift_type="fixed",
            entry_time=time(8, 0),
            exit_time=time(16, 30),
            grace_period_minutes=5,
            early_departure_tolerance_minutes=5,
            has_break=True,
            break_duration_minutes=30,
            unmarked_break_penalty_minutes=30,
            expected_work_minutes=480,
            generates_overtime=True,
            is_overnight=False,
            is_active=True
        )
        db.add(planta_shift)
        db.commit()

    emp = db.query(Employee).filter(Employee.id == 69).first()
    emp.generates_holiday_overtime = True
    db.commit()
    emp_shift = db.query(EmployeeShift).filter(EmployeeShift.employee_id == emp.id, EmployeeShift.shift_id == planta_shift.id).first()
    if not emp_shift:
        db.add(EmployeeShift(employee_id=emp.id, shift_id=planta_shift.id, effective_from=date(2026, 11, 1), days_of_week="1,2,3,4,5,6,7", is_active=True))
        db.commit()

    # Domingo 2026-11-08: 07:29:13 a 19:05:25 (11.6 hrs - 30 min = 11.1 hrs netas / 666 min)
    sun_date = date(2026, 11, 8)
    assert sun_date.isoweekday() == 7

    p_in = AttendanceRaw(employee_id=emp.id, user_pin=emp.biometric_pin, timestamp=datetime(2026, 11, 8, 7, 29, 13), punch_state=0)
    p_out = AttendanceRaw(employee_id=emp.id, user_pin=emp.biometric_pin, timestamp=datetime(2026, 11, 8, 19, 5, 25), punch_state=1)
    db.add_all([p_in, p_out])
    db.commit()

    rec_sun = AttendanceCalculationEngine.process_day(db, emp, sun_date, force_recalculate=True)
    assert rec_sun.shift.code == "jornada_diurna_planta"
    assert rec_sun.regular_minutes == 0
    assert rec_sun.overtime_100_minutes == rec_sun.total_worked_minutes
    assert rec_sun.overtime_50_minutes == 0


def test_afternoon_punch_does_not_cascade_into_false_night_shift(shift_test_db):
    """Verifica que una marcacion de salida vespertina (ej. 17:32) no se asigne erroneamente a turno nocturno
    ni capture la marcacion de la manana siguiente (08:01), garantizando que el sabado tenga sus marcaciones completas."""
    db = shift_test_db
    emp = db.query(Employee).filter(Employee.id == 69).first()
    emp.generates_holiday_overtime = True
    db.commit()

    # Asegurar turnos planta y noche asignados con vigencia desde enero
    planta = db.query(Shift).filter(Shift.code == "jornada_diurna_planta").first()
    if not planta:
        planta = Shift(
            id=9,
            code="jornada_diurna_planta",
            name="Jornada Diurna Planta",
            shift_type="fixed",
            entry_time=time(8, 0),
            exit_time=time(16, 30),
            grace_period_minutes=5,
            early_departure_tolerance_minutes=5,
            has_break=True,
            break_duration_minutes=30,
            expected_work_minutes=480,
            generates_overtime=True,
            is_overnight=False,
            is_active=True
        )
        db.add(planta)
        db.commit()

    noche = db.query(Shift).filter(Shift.code == "TURNO_NOCTURNO").first()
    if not noche:
        noche = Shift(
            id=2,
            code="TURNO_NOCTURNO",
            name="Jornada Nocturna Rotativa",
            shift_type="night",
            entry_time=time(20, 0),
            exit_time=time(8, 0),
            grace_period_minutes=5,
            early_departure_tolerance_minutes=5,
            has_break=True,
            break_duration_minutes=30,
            expected_work_minutes=480,
            generates_overtime=True,
            is_overnight=True,
            is_active=True
        )
        db.add(noche)
        db.commit()

    for s_obj in [planta, noche]:
        es = db.query(EmployeeShift).filter(EmployeeShift.employee_id == emp.id, EmployeeShift.shift_id == s_obj.id).first()
        if not es:
            db.add(EmployeeShift(employee_id=emp.id, shift_id=s_obj.id, effective_from=date(2026, 1, 1), days_of_week="1,2,3,4,5,6,7", is_active=True))
        else:
            es.effective_from = date(2026, 1, 1)
    db.commit()

    d1 = date(2026, 10, 30) # Viernes: solo marco salida a las 17:32
    d2 = date(2026, 10, 31) # Sabado: marco 08:01 y 13:02

    p_fri_out = AttendanceRaw(employee_id=emp.id, user_pin=emp.biometric_pin, timestamp=datetime(2026, 10, 30, 17, 32, 9), punch_state=1)
    p_sat_in = AttendanceRaw(employee_id=emp.id, user_pin=emp.biometric_pin, timestamp=datetime(2026, 10, 31, 8, 1, 0), punch_state=1)
    p_sat_out = AttendanceRaw(employee_id=emp.id, user_pin=emp.biometric_pin, timestamp=datetime(2026, 10, 31, 13, 2, 2), punch_state=1)
    db.add_all([p_fri_out, p_sat_in, p_sat_out])
    db.commit()

    # Procesar viernes
    rec_fri = AttendanceCalculationEngine.process_day(db, emp, d1, force_recalculate=True)
    assert rec_fri.shift.is_overnight is False  # NO debe ser nocturno
    assert rec_fri.status == "missing_punch"

    # Procesar sabado
    rec_sat = AttendanceCalculationEngine.process_day(db, emp, d2, force_recalculate=True)
    assert rec_sat.first_check_in == datetime(2026, 10, 31, 8, 1, 0)
    assert rec_sat.last_check_out == datetime(2026, 10, 31, 13, 2, 2)
    assert rec_sat.status == "present"
    assert rec_sat.regular_minutes == 0
    assert rec_sat.overtime_100_minutes == rec_sat.total_worked_minutes
