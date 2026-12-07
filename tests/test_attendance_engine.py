import pytest
from datetime import datetime, date, time
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models.department import Department
from app.models.shift import Shift, EmployeeShift
from app.models.employee import Employee
from app.models.attendance_raw import AttendanceRaw
from app.models.attendance_record import AttendanceProcessed
from app.models.leave import Leave
from app.services.attendance_engine import AttendanceCalculationEngine

@pytest.fixture
def test_db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)
    session = Session()
    yield session
    session.close()

def test_attendance_punctual_shift(test_db):
    """Prueba de cálculo para jornada normal diurna y puntual."""
    shift = Shift(
        code="DIURNA",
        name="Oficina 08:00 - 17:00",
        shift_type="fixed",
        entry_time=time(8, 0),
        exit_time=time(17, 0),
        grace_period_minutes=5,
        has_break=True,
        break_duration_minutes=60,
        expected_work_minutes=480
    )
    test_db.add(shift)
    test_db.flush()

    emp = Employee(
        employee_code="EMP-100",
        biometric_pin="100",
        first_name="Juan",
        last_name="Perez",
        is_active=True
    )
    test_db.add(emp)
    test_db.flush()

    test_db.add(EmployeeShift(
        employee_id=emp.id,
        shift_id=shift.id,
        effective_from=date(2026, 1, 1),
        days_of_week="1,2,3,4,5"
    ))

    # Entrada a las 07:58 (Puntual), Salida a las 17:05
    target_date = date(2026, 10, 14) # Miércoles
    test_db.add(AttendanceRaw(
        user_pin="100",
        employee_id=emp.id,
        timestamp=datetime(2026, 10, 14, 7, 58, 0),
        punch_state=0
    ))
    test_db.add(AttendanceRaw(
        user_pin="100",
        employee_id=emp.id,
        timestamp=datetime(2026, 10, 14, 17, 5, 0),
        punch_state=1
    ))
    test_db.commit()

    processed = AttendanceCalculationEngine.process_day(test_db, emp, target_date)

    assert processed.status == "present"
    assert processed.late_minutes == 0
    assert processed.early_departure_minutes == 0
    assert processed.total_worked_minutes > 400

def test_attendance_late_arrival(test_db):
    """Prueba de atraso superando el período de gracia."""
    shift = Shift(
        code="DIURNA",
        name="Oficina 08:00 - 17:00",
        entry_time=time(8, 0),
        exit_time=time(17, 0),
        grace_period_minutes=5,
        expected_work_minutes=480
    )
    test_db.add(shift)
    test_db.flush()

    emp = Employee(
        employee_code="EMP-101",
        biometric_pin="101",
        first_name="Maria",
        last_name="Gomez",
        is_active=True
    )
    test_db.add(emp)
    test_db.flush()

    test_db.add(EmployeeShift(
        employee_id=emp.id,
        shift_id=shift.id,
        effective_from=date(2026, 1, 1),
        days_of_week="1,2,3,4,5"
    ))

    # Entrada a las 08:25 (25 minutos de atraso, supera gracia de 5 min)
    target_date = date(2026, 10, 15) # Jueves
    test_db.add(AttendanceRaw(
        user_pin="101",
        employee_id=emp.id,
        timestamp=datetime(2026, 10, 15, 8, 25, 0),
        punch_state=0
    ))
    test_db.add(AttendanceRaw(
        user_pin="101",
        employee_id=emp.id,
        timestamp=datetime(2026, 10, 15, 17, 0, 0),
        punch_state=1
    ))
    test_db.commit()

    processed = AttendanceCalculationEngine.process_day(test_db, emp, target_date)

    assert processed.status == "late"
    assert processed.late_minutes == 25

def test_attendance_overnight_shift(test_db):
    """Prueba de turno nocturno que cruza la medianoche (22:00 -> 06:00 del día siguiente)."""
    shift = Shift(
        code="NOCTURNO",
        name="Noche 22:00 - 06:00",
        shift_type="night",
        entry_time=time(22, 0),
        exit_time=time(6, 0),
        is_overnight=True, # Cruza medianoche
        grace_period_minutes=10,
        expected_work_minutes=480
    )
    test_db.add(shift)
    test_db.flush()

    emp = Employee(
        employee_code="EMP-102",
        biometric_pin="102",
        first_name="Pedro",
        last_name="Nocturno",
        is_active=True
    )
    test_db.add(emp)
    test_db.flush()

    test_db.add(EmployeeShift(
        employee_id=emp.id,
        shift_id=shift.id,
        effective_from=date(2026, 1, 1),
        days_of_week="1,2,3,4,5"
    ))

    # Entrada a las 21:55 del día 16, Salida a las 06:05 del día 17
    target_date = date(2026, 10, 16)
    test_db.add(AttendanceRaw(
        user_pin="102",
        employee_id=emp.id,
        timestamp=datetime(2026, 10, 16, 21, 55, 0),
        punch_state=0
    ))
    test_db.add(AttendanceRaw(
        user_pin="102",
        employee_id=emp.id,
        timestamp=datetime(2026, 10, 17, 6, 5, 0),
        punch_state=1
    ))
    test_db.commit()

    processed = AttendanceCalculationEngine.process_day(test_db, emp, target_date)

    assert processed.status == "present"
    assert processed.late_minutes == 0
    assert processed.first_check_in.day == 16
    assert processed.last_check_out.day == 17

def test_attendance_missing_punch(test_db):
    """Prueba de marcación incompleta: registró entrada pero olvidó marcar salida."""
    shift = Shift(
        code="DIURNA",
        name="Oficina 08:00 - 17:00",
        entry_time=time(8, 0),
        exit_time=time(17, 0)
    )
    test_db.add(shift)
    test_db.flush()

    emp = Employee(employee_code="EMP-103", biometric_pin="103", first_name="Ana", last_name="Sola", is_active=True)
    test_db.add(emp)
    test_db.flush()

    test_db.add(EmployeeShift(employee_id=emp.id, shift_id=shift.id, effective_from=date(2026, 1, 1), days_of_week="1,2,3,4,5"))

    # Solo 1 marcación
    target_date = date(2026, 10, 14)
    test_db.add(AttendanceRaw(user_pin="103", employee_id=emp.id, timestamp=datetime(2026, 10, 14, 8, 2, 0), punch_state=0))
    test_db.commit()

    processed = AttendanceCalculationEngine.process_day(test_db, emp, target_date)

    assert processed.status == "missing_punch"
    assert processed.first_check_in is not None
    assert processed.last_check_out is None

def test_fixed_shift_4_punches_deducts_real_break(test_db):
    """Horario Fijo (08:00 a 17:30): Si marca 4 veces, descuenta el tiempo real de almuerzo."""
    shift = Shift(
        code="OFICINA_REGULAR",
        name="Jornada Diurna Oficina",
        entry_time=time(8, 0),
        exit_time=time(17, 30),
        grace_period_minutes=5,
        has_break=True,
        break_duration_minutes=30,
        unmarked_break_penalty_minutes=60,
        expected_work_minutes=540 # 9 horas netas
    )
    test_db.add(shift)
    test_db.flush()

    emp = Employee(employee_code="EMP-104", biometric_pin="104", first_name="Carlos", last_name="Fijo", is_active=True)
    test_db.add(emp)
    test_db.flush()

    test_db.add(EmployeeShift(employee_id=emp.id, shift_id=shift.id, effective_from=date(2026, 1, 1), days_of_week="1,2,3,4,5"))

    target_date = date(2026, 10, 14)
    # 4 marcaciones: Entrada 08:00, Salida Almuerzo 13:00, Entrada Almuerzo 13:30, Salida Final 17:30
    test_db.add(AttendanceRaw(user_pin="104", employee_id=emp.id, timestamp=datetime(2026, 10, 14, 8, 0, 0), punch_state=0))
    test_db.add(AttendanceRaw(user_pin="104", employee_id=emp.id, timestamp=datetime(2026, 10, 14, 13, 0, 0), punch_state=1))
    test_db.add(AttendanceRaw(user_pin="104", employee_id=emp.id, timestamp=datetime(2026, 10, 14, 13, 30, 0), punch_state=0))
    test_db.add(AttendanceRaw(user_pin="104", employee_id=emp.id, timestamp=datetime(2026, 10, 14, 17, 30, 0), punch_state=1))
    test_db.commit()

    processed = AttendanceCalculationEngine.process_day(test_db, emp, target_date)

    assert processed.status == "present"
    assert processed.break_minutes == 30
    assert processed.total_worked_minutes == 540
    assert processed.regular_minutes == 540
    assert processed.overtime_day_minutes == 0

def test_fixed_shift_2_punches_applies_unmarked_penalty(test_db):
    """Horario Fijo (08:00 a 17:30): Si solo marca 2 veces, descuenta los 60 min configurables."""
    shift = Shift(
        code="OFICINA_REGULAR",
        name="Jornada Diurna Oficina",
        entry_time=time(8, 0),
        exit_time=time(17, 30),
        grace_period_minutes=5,
        has_break=True,
        break_duration_minutes=30,
        unmarked_break_penalty_minutes=60,
        expected_work_minutes=540
    )
    test_db.add(shift)
    test_db.flush()

    emp = Employee(employee_code="EMP-105", biometric_pin="105", first_name="Laura", last_name="Penalizada", is_active=True)
    test_db.add(emp)
    test_db.flush()

    test_db.add(EmployeeShift(employee_id=emp.id, shift_id=shift.id, effective_from=date(2026, 1, 1), days_of_week="1,2,3,4,5"))

    target_date = date(2026, 10, 14)
    # 2 marcaciones: Entrada 08:00, Salida 17:30 (570 min transcurridos - 60 min multa = 510 min)
    test_db.add(AttendanceRaw(user_pin="105", employee_id=emp.id, timestamp=datetime(2026, 10, 14, 8, 0, 0), punch_state=0))
    test_db.add(AttendanceRaw(user_pin="105", employee_id=emp.id, timestamp=datetime(2026, 10, 14, 17, 30, 0), punch_state=1))
    test_db.commit()

    processed = AttendanceCalculationEngine.process_day(test_db, emp, target_date)

    assert processed.status == "present"
    assert processed.break_minutes == 60
    assert processed.total_worked_minutes == 510
    assert processed.regular_minutes == 510
    assert processed.overtime_day_minutes == 0

def test_fixed_shift_with_overtime_hours(test_db):
    """Horario Fijo: Salida extendida a las 19:00 genera horas extras limpias (sin dinero)."""
    shift = Shift(
        code="OFICINA_REGULAR",
        name="Jornada Diurna Oficina",
        entry_time=time(8, 0),
        exit_time=time(17, 30),
        grace_period_minutes=5,
        has_break=True,
        break_duration_minutes=30,
        unmarked_break_penalty_minutes=60,
        expected_work_minutes=540
    )
    test_db.add(shift)
    test_db.flush()

    emp = Employee(employee_code="EMP-106", biometric_pin="106", first_name="Roberto", last_name="Extra", is_active=True)
    test_db.add(emp)
    test_db.flush()

    test_db.add(EmployeeShift(employee_id=emp.id, shift_id=shift.id, effective_from=date(2026, 1, 1), days_of_week="1,2,3,4,5"))

    target_date = date(2026, 10, 14)
    # Entrada 08:00, Salida 19:00 = 660 min transcurridos - 60 min almuerzo = 600 min trabajados
    # Horas Turno = 540 min (9h), Horas Extras = 60 min (1h)
    test_db.add(AttendanceRaw(user_pin="106", employee_id=emp.id, timestamp=datetime(2026, 10, 14, 8, 0, 0), punch_state=0))
    test_db.add(AttendanceRaw(user_pin="106", employee_id=emp.id, timestamp=datetime(2026, 10, 14, 19, 0, 0), punch_state=1))
    test_db.commit()

    processed = AttendanceCalculationEngine.process_day(test_db, emp, target_date)

    assert processed.break_minutes == 60
    assert processed.total_worked_minutes == 600
    assert processed.regular_minutes == 540
    assert processed.overtime_day_minutes == 60

def test_12h_rotative_shifts_diurno_and_nocturno(test_db):
    """Turnos de 12 horas rotativos: Diurno (08:00-20:00) y Nocturno (20:00-08:00 +1) con 1h almuerzo."""
    shift_dia = Shift(
        code="TURNO_DIURNO_12H",
        name="Turno Diurno 12 Horas",
        shift_type="rotative",
        entry_time=time(8, 0),
        exit_time=time(20, 0),
        is_overnight=False,
        break_duration_minutes=60,
        unmarked_break_penalty_minutes=60,
        expected_work_minutes=660 # 11 horas netas
    )
    shift_noche = Shift(
        code="TURNO_NOCTURNO_12H",
        name="Turno Nocturno 12 Horas",
        shift_type="rotative",
        entry_time=time(20, 0),
        exit_time=time(8, 0),
        is_overnight=True,
        break_duration_minutes=60,
        unmarked_break_penalty_minutes=60,
        expected_work_minutes=660 # 11 horas netas
    )
    test_db.add_all([shift_dia, shift_noche])
    test_db.flush()

    emp_dia = Employee(employee_code="EMP-107", biometric_pin="107", first_name="Marcos", last_name="Dia12", is_active=True)
    emp_noche = Employee(employee_code="EMP-108", biometric_pin="108", first_name="Lucia", last_name="Noche12", is_active=True)
    test_db.add_all([emp_dia, emp_noche])
    test_db.flush()

    test_db.add(EmployeeShift(employee_id=emp_dia.id, shift_id=shift_dia.id, effective_from=date(2026, 1, 1), days_of_week="1,2,3,4,5,6,7"))
    test_db.add(EmployeeShift(employee_id=emp_noche.id, shift_id=shift_noche.id, effective_from=date(2026, 1, 1), days_of_week="1,2,3,4,5,6,7"))

    # 1. Test Diurno: 08:00 a 20:00 (720 min - 60 min almuerzo = 660 min = 11h)
    d1 = date(2026, 10, 14)
    test_db.add(AttendanceRaw(user_pin="107", employee_id=emp_dia.id, timestamp=datetime(2026, 10, 14, 8, 0, 0), punch_state=0))
    test_db.add(AttendanceRaw(user_pin="107", employee_id=emp_dia.id, timestamp=datetime(2026, 10, 14, 20, 0, 0), punch_state=1))

    # 2. Test Nocturno: 20:00 día 14 a 08:00 día 15 (720 min - 60 min comida = 660 min = 11h)
    test_db.add(AttendanceRaw(user_pin="108", employee_id=emp_noche.id, timestamp=datetime(2026, 10, 14, 20, 0, 0), punch_state=0))
    test_db.add(AttendanceRaw(user_pin="108", employee_id=emp_noche.id, timestamp=datetime(2026, 10, 15, 8, 0, 0), punch_state=1))
    test_db.commit()

    proc_dia = AttendanceCalculationEngine.process_day(test_db, emp_dia, d1)
    assert proc_dia.status == "present"
    assert proc_dia.break_minutes == 60
    assert proc_dia.total_worked_minutes == 660
    assert proc_dia.regular_minutes == 660
    assert proc_dia.overtime_day_minutes == 0

    proc_noche = AttendanceCalculationEngine.process_day(test_db, emp_noche, d1)
    assert proc_noche.status == "present"
    assert proc_noche.break_minutes == 60
    assert proc_noche.total_worked_minutes == 660
    assert proc_noche.regular_minutes == 660
    assert proc_noche.first_check_in.day == 14
    assert proc_noche.last_check_out.day == 15

def test_rotative_employee_multi_shift_auto_match(test_db):
    """Un mismo empleado tiene asignados AMBOS turnos (Diurno 12h y Nocturno 12h). El sistema auto-asocia según la hora marcada."""
    shift_dia = Shift(
        code="ROT_DIA_12",
        name="Turno Rotativo Día 12h",
        entry_time=time(8, 0),
        exit_time=time(20, 0),
        is_overnight=False,
        break_duration_minutes=60,
        unmarked_break_penalty_minutes=60,
        expected_work_minutes=660
    )
    shift_noche = Shift(
        code="ROT_NOCHE_12",
        name="Turno Rotativo Noche 12h",
        entry_time=time(20, 0),
        exit_time=time(8, 0),
        is_overnight=True,
        break_duration_minutes=60,
        unmarked_break_penalty_minutes=60,
        expected_work_minutes=660
    )
    test_db.add_all([shift_dia, shift_noche])
    test_db.flush()

    emp = Employee(employee_code="EMP-ROT-1", biometric_pin="999", first_name="Pedro", last_name="Rotativo", is_active=True)
    test_db.add(emp)
    test_db.flush()

    # Asignar AMBOS turnos activos al empleado
    test_db.add(EmployeeShift(employee_id=emp.id, shift_id=shift_dia.id, effective_from=date(2026, 1, 1), days_of_week="1,2,3,4,5,6,7", is_active=True))
    test_db.add(EmployeeShift(employee_id=emp.id, shift_id=shift_noche.id, effective_from=date(2026, 1, 1), days_of_week="1,2,3,4,5,6,7", is_active=True))

    # Día 1: Pedro trabaja en el turno diurno (07:55 a 20:05)
    d_dia = date(2026, 10, 14)
    test_db.add(AttendanceRaw(user_pin="999", employee_id=emp.id, timestamp=datetime(2026, 10, 14, 7, 55, 0), punch_state=0))
    test_db.add(AttendanceRaw(user_pin="999", employee_id=emp.id, timestamp=datetime(2026, 10, 14, 20, 5, 0), punch_state=1))

    # Día 2: Pedro trabaja en el turno nocturno (19:50 día 15 a 08:05 día 16)
    d_noche = date(2026, 10, 15)
    test_db.add(AttendanceRaw(user_pin="999", employee_id=emp.id, timestamp=datetime(2026, 10, 15, 19, 50, 0), punch_state=0))
    test_db.add(AttendanceRaw(user_pin="999", employee_id=emp.id, timestamp=datetime(2026, 10, 16, 8, 5, 0), punch_state=1))
    test_db.commit()

    # Procesar Día 1: Debe detectar automáticamente turno diurno
    res_dia = AttendanceCalculationEngine.process_day(test_db, emp, d_dia)
    assert res_dia.shift.code == "ROT_DIA_12"
    assert res_dia.status == "present"
    assert res_dia.regular_minutes == 660
    assert res_dia.overtime_day_minutes == 10
    assert res_dia.total_worked_minutes == 670

    # Procesar Día 2: Debe detectar automáticamente turno nocturno
    res_noche = AttendanceCalculationEngine.process_day(test_db, emp, d_noche)
    assert res_noche.shift.code == "ROT_NOCHE_12"
    assert res_noche.status == "present"
    assert res_noche.first_check_in.day == 15
    assert res_noche.last_check_out.day == 16
    assert res_noche.regular_minutes == 660
    assert res_noche.overtime_night_minutes == 15
    assert res_noche.total_worked_minutes == 675

    # Procesar Día 3 (Día 16): Pedro descansó tras salir a las 08:05. Debe ser descanso, no falta ni atraso
    d_descanso = date(2026, 10, 16)
    res_descanso = AttendanceCalculationEngine.process_day(test_db, emp, d_descanso)
    assert res_descanso.status == "rest_day"
    assert res_descanso.total_worked_minutes == 0
    assert "Descanso post-turno nocturno" in (res_descanso.notes or "")

def test_manual_punch_correction_and_recalculation(test_db):
    """Prueba de corrección manual de marcación incompleta y recálculo con soporte de cambio de día."""
    shift = Shift(
        code="DIURNA_TEST",
        name="Turno Oficina 08:00 - 17:00",
        entry_time=time(8, 0),
        exit_time=time(17, 0),
        grace_period_minutes=5,
        has_break=True,
        break_duration_minutes=60,
        expected_work_minutes=480
    )
    test_db.add(shift)
    test_db.flush()

    emp = Employee(employee_code="EMP-CORR", biometric_pin="555", first_name="Juan", last_name="Correccion", is_active=True)
    test_db.add(emp)
    test_db.flush()

    test_db.add(EmployeeShift(employee_id=emp.id, shift_id=shift.id, effective_from=date(2026, 1, 1), days_of_week="1,2,3,4,5"))

    # 1. Caso Incompleto: Sólo registró entrada
    d1 = date(2026, 11, 20)
    test_db.add(AttendanceRaw(user_pin="555", employee_id=emp.id, timestamp=datetime(2026, 11, 20, 8, 0, 0), punch_state=0))
    test_db.commit()

    record = AttendanceCalculationEngine.process_day(test_db, emp, d1)
    assert record.status == "missing_punch"
    assert record.total_worked_minutes == 0

    # 2. El supervisor completa la salida manualmente a las 17:00
    updated = AttendanceCalculationEngine.apply_manual_punch_correction(
        test_db,
        record,
        new_check_out=datetime(2026, 11, 20, 17, 0, 0),
        reason="Olvido de marcar validado en garita"
    )

    assert updated.status == "present"
    assert updated.total_worked_minutes == 480
    assert updated.regular_minutes == 480
    assert updated.is_manually_corrected is True
    assert "Olvido de marcar validado en garita" in updated.notes

def test_manual_punch_correction_overnight_shift(test_db):
    """Prueba de corrección manual para turno nocturno con salida al día siguiente (+1 día)."""
    shift = Shift(
        code="NOCTURNO_TEST",
        name="Turno Nocturno 22:00 - 06:00",
        entry_time=time(22, 0),
        exit_time=time(6, 0),
        is_overnight=True,
        has_break=False,
        expected_work_minutes=480
    )
    test_db.add(shift)
    test_db.flush()

    emp = Employee(employee_code="EMP-NOC", biometric_pin="777", first_name="Mario", last_name="Noche", is_active=True)
    test_db.add(emp)
    test_db.flush()

    test_db.add(EmployeeShift(employee_id=emp.id, shift_id=shift.id, effective_from=date(2026, 1, 1), days_of_week="1,2,3,4,5"))

    d = date(2026, 11, 21)
    # Entrada a las 22:00
    test_db.add(AttendanceRaw(user_pin="777", employee_id=emp.id, timestamp=datetime(2026, 11, 21, 22, 0, 0), punch_state=0))
    test_db.commit()

    record = AttendanceCalculationEngine.process_day(test_db, emp, d)
    assert record.status == "missing_punch"

    # Supervisor ingresa salida del día siguiente (2026-11-22 06:00:00)
    updated = AttendanceCalculationEngine.apply_manual_punch_correction(
        test_db,
        record,
        new_check_out=datetime(2026, 11, 22, 6, 0, 0),
        reason="Turno nocturno completado"
    )

    assert updated.status == "present"
    assert updated.total_worked_minutes == 480
    assert updated.first_check_in.day == 21
    assert updated.last_check_out.day == 22
    assert updated.is_manually_corrected is True
