import pytest
from datetime import date, datetime, time
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models.employee import Employee
from app.models.shift import Shift, EmployeeShift
from app.models.attendance_raw import AttendanceRaw
from app.models.holiday import Holiday
from app.services.attendance_engine import AttendanceCalculationEngine
from app.services.report_generator import ReportGeneratorService

@pytest.fixture
def holiday_test_db():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool
    )
    Base.metadata.create_all(bind=engine)
    TestingSession = sessionmaker(bind=engine)
    db = TestingSession()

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
        generates_overtime=True,
        is_overnight=False,
        is_active=True
    )
    db.add(shift)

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

    emp_shift = EmployeeShift(
        employee_id=emp.id,
        shift_id=shift.id,
        effective_from=date(2026, 1, 1),
        days_of_week="1,2,3,4,5,6,7",
        is_active=True
    )
    db.add(emp_shift)
    db.commit()

    yield db
    db.close()

def test_holiday_independent_column_in_reports(holiday_test_db):
    """Verifica que el reporte genere la columna independiente 'Feriado 100%' y no la mezcle con 'Ext 100%'."""
    db = holiday_test_db
    emp = db.query(Employee).filter(Employee.id == 69).first()
    emp.generates_holiday_overtime = True
    db.commit()

    # 1. Registrar Feriado Oficial del 10 de Agosto
    holiday = Holiday(name="Primer Grito de Independencia", date=date(2026, 8, 10), is_recurring=True)
    db.add(holiday)
    db.commit()

    # 2. Empleado trabaja 11 horas (08:30 a 19:30) en el día feriado -> 10h netas (100% de las horas van a feriado al 100%)
    d_holiday = date(2026, 8, 10)
    p_in_h = AttendanceRaw(employee_id=emp.id, user_pin=emp.biometric_pin, timestamp=datetime(2026, 8, 10, 8, 30, 0), punch_state=0)
    p_out_h = AttendanceRaw(employee_id=emp.id, user_pin=emp.biometric_pin, timestamp=datetime(2026, 8, 10, 19, 30, 0), punch_state=1)
    db.add_all([p_in_h, p_out_h])
    db.commit()

    # 3. Procesar asistencia
    rec_h = AttendanceCalculationEngine.process_day(db, emp, d_holiday, force_recalculate=True)
    assert rec_h.day_type == "holiday"
    assert rec_h.regular_minutes == 0 # 0 horas normales en feriado
    assert rec_h.overtime_100_minutes == 600 # 10 horas completas al 100% en feriado

    # 4. Generar reporte diario y verificar columnas independientes
    rep_data = ReportGeneratorService.get_report_data(
        db=db,
        report_type="diario",
        start_date=d_holiday,
        end_date=d_holiday,
        employee_id=emp.id
    )

    headers = rep_data["headers"]
    assert "Horas Normal" in headers
    assert "Ext 100%" in headers
    assert "Feriado 100%" in headers

    row = rep_data["rows"][0]
    idx_reg = headers.index("Horas Normal")
    idx_ext_100 = headers.index("Ext 100%")
    idx_holiday_100 = headers.index("Feriado 100%")

    # En día feriado: 'Feriado 100%' debe tener '10.0 hrs', 'Horas Normal' debe ser '0.0 hrs' y 'Ext 100%' '-'
    assert row[idx_reg] == "0.0 hrs"
    assert row[idx_holiday_100] == "10.0 hrs"
    assert row[idx_ext_100] == "-"

def test_recurring_holiday_detection(holiday_test_db):
    """Verifica que un feriado marcado como anual recurrente sea reconocido en años futuros."""
    db = holiday_test_db
    holiday = Holiday(name="Navidad", date=date(2025, 12, 25), is_recurring=True)
    db.add(holiday)
    db.commit()

    detected = AttendanceCalculationEngine.is_holiday(db, date(2026, 12, 25))
    assert detected is not None
    assert detected.name == "Navidad"

def test_employee_generates_holiday_overtime_toggle(holiday_test_db):
    """Verifica el comportamiento según el toggle generates_holiday_overtime:
    - Si True (por defecto): 0h normales y 100% de las horas trabajadas en feriado van a Horas Extras 100%.
    - Si False: hasta 8h se consideran normales y solo el exceso sobre 8h va a Horas Extras 100%.
    """
    db = holiday_test_db
    emp = db.query(Employee).filter(Employee.id == 69).first()
    emp.generates_holiday_overtime = True
    db.commit()

    holiday = Holiday(name="Independencia", date=date(2026, 10, 9), is_recurring=True)
    db.add(holiday)
    db.commit()

    d_holiday = date(2026, 10, 9)
    # 08:30 a 19:30 con 1h almuerzo = 10 horas trabajadas netas (600 minutos)
    p_in = AttendanceRaw(employee_id=emp.id, user_pin=emp.biometric_pin, timestamp=datetime(2026, 10, 9, 8, 30, 0), punch_state=0)
    p_out = AttendanceRaw(employee_id=emp.id, user_pin=emp.biometric_pin, timestamp=datetime(2026, 10, 9, 19, 30, 0), punch_state=1)
    db.add_all([p_in, p_out])
    db.commit()

    # Caso 1: generates_holiday_overtime = False
    emp.generates_holiday_overtime = False
    db.commit()
    rec_false = AttendanceCalculationEngine.process_day(db, emp, d_holiday, force_recalculate=True)
    assert rec_false.regular_minutes == 480  # 8.0 hrs normales
    # Desde v1.0.5 el excedente con la casilla desactivada se reporta en Ext 50%
    assert rec_false.overtime_50_minutes == 120
    assert rec_false.overtime_100_minutes == 0

    rep_data_false = ReportGeneratorService.get_report_data(
        db=db, report_type="diario", start_date=d_holiday, end_date=d_holiday, employee_id=emp.id
    )
    headers = rep_data_false["headers"]
    idx_reg = headers.index("Horas Normal")
    idx_holiday_100 = headers.index("Feriado 100%")
    row_false = rep_data_false["rows"][0]
    assert row_false[idx_reg] == "8.0 hrs"
    assert row_false[headers.index("Ext 50%")] == "2.0 hrs"
    assert row_false[idx_holiday_100] == "-"

    # Caso 2: generates_holiday_overtime = True
    emp.generates_holiday_overtime = True
    db.commit()
    rec_true = AttendanceCalculationEngine.process_day(db, emp, d_holiday, force_recalculate=True)
    assert rec_true.regular_minutes == 0  # 0.0 hrs normales
    assert rec_true.overtime_100_minutes == 600  # 10.0 hrs al 100%

    rep_data_true = ReportGeneratorService.get_report_data(
        db=db, report_type="diario", start_date=d_holiday, end_date=d_holiday, employee_id=emp.id
    )
    row_true = rep_data_true["rows"][0]
    assert row_true[idx_reg] == "0.0 hrs"
    assert row_true[idx_holiday_100] == "10.0 hrs"

