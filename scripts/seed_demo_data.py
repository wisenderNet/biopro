import os
import sys
import logging
from datetime import datetime, date, time, timedelta

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.database import SessionLocal
from app.models.department import Department
from app.models.shift import Shift, EmployeeShift
from app.models.employee import Employee
from app.models.device import Device
from app.models.attendance_raw import AttendanceRaw
from app.models.holiday import Holiday
from app.models.leave import Leave
from app.services.attendance_engine import AttendanceCalculationEngine

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("seed_data")

def seed():
    db = SessionLocal()
    try:
        # 1. Departamentos
        if db.query(Department).count() == 0:
            logger.info("Sembrando departamentos iniciales...")
            depts = [
                Department(code="ADM", name="Administración", description="Gestión administrativa y financiera"),
                Department(code="RRHH", name="Recursos Humanos", description="Gestión de talento humano y nómina"),
                Department(code="TI", name="Tecnología de la Información", description="Infraestructura, desarrollo y soporte"),
                Department(code="OPS", name="Operaciones y Logística", description="Operación en planta y distribución")
            ]
            db.add_all(depts)
            db.commit()

        ti_dept = db.query(Department).filter(Department.code == "TI").first()
        ops_dept = db.query(Department).filter(Department.code == "OPS").first()
        adm_dept = db.query(Department).filter(Department.code == "ADM").first()

        # 2. Turnos
        if db.query(Shift).count() == 0:
            logger.info("Sembrando turnos de trabajo configurables...")
            shifts = [
                Shift(
                    code="OFICINA_REGULAR",
                    name="Jornada Diurna Oficina (08:00 - 17:00)",
                    shift_type="fixed",
                    entry_time=time(8, 0),
                    exit_time=time(17, 0),
                    grace_period_minutes=5,
                    late_tolerance_minutes=30,
                    early_departure_tolerance_minutes=5,
                    has_break=True,
                    break_start=time(13, 0),
                    break_end=time(14, 0),
                    break_duration_minutes=60,
                    is_overnight=False,
                    expected_work_minutes=480
                ),
                Shift(
                    code="TURNO_NOCTURNO",
                    name="Jornada Nocturna Rotativa (22:00 - 06:00)",
                    shift_type="night",
                    entry_time=time(22, 0),
                    exit_time=time(6, 0),
                    grace_period_minutes=10,
                    late_tolerance_minutes=30,
                    early_departure_tolerance_minutes=10,
                    has_break=True,
                    break_duration_minutes=45,
                    is_overnight=True, # Cruza medianoche
                    expected_work_minutes=480
                ),
                Shift(
                    code="MEDIO_TIEMPO",
                    name="Turno Medio Tiempo Matutino (08:00 - 13:00)",
                    shift_type="fixed",
                    entry_time=time(8, 0),
                    exit_time=time(13, 0),
                    grace_period_minutes=5,
                    has_break=False,
                    is_overnight=False,
                    expected_work_minutes=300
                )
            ]
            db.add_all(shifts)
            db.commit()

        shift_office = db.query(Shift).filter(Shift.code == "OFICINA_REGULAR").first()
        shift_night = db.query(Shift).filter(Shift.code == "TURNO_NOCTURNO").first()

        # 3. Dispositivo SenseFace 2A
        if db.query(Device).count() == 0:
            logger.info("Sembrando dispositivo biométrico SenseFace 2A...")
            dev = Device(
                name="SenseFace 2A — Entrada Principal",
                ip_address="192.168.102.150",
                port=9095,
                comm_key=0,
                connection_type="adms",
                model="ZKTeco SenseFace 2A",
                status="online",
                serial_number="SF2A-2026-0019",
                firmware_version="Ver 1.4.2",
                auto_sync_enabled=True,
                sync_interval_minutes=5,
                last_sync_at=datetime.utcnow()
            )
            db.add(dev)
            db.commit()

        device = db.query(Device).first()

        # 4. Empleados de Demostración
        if db.query(Employee).count() == 0:
            logger.info("Sembrando catálogo de empleados...")
            employees_data = [
                Employee(
                    employee_code="EMP-001",
                    biometric_pin="101",
                    first_name="Carlos",
                    last_name="Mendoza",
                    document_id="0918273645",
                    department_id=ti_dept.id if ti_dept else None,
                    position="Líder de Desarrollo",
                    email="carlos.mendoza@empresa.local",
                    hire_date=date(2023, 1, 15),
                    is_active=True
                ),
                Employee(
                    employee_code="EMP-002",
                    biometric_pin="102",
                    first_name="Andrea",
                    last_name="Salazar",
                    document_id="0928374651",
                    department_id=adm_dept.id if adm_dept else None,
                    position="Coordinadora Administrativa",
                    email="andrea.salazar@empresa.local",
                    hire_date=date(2023, 3, 1),
                    is_active=True
                ),
                Employee(
                    employee_code="EMP-003",
                    biometric_pin="103",
                    first_name="Fernando",
                    last_name="Gómez",
                    document_id="0937482910",
                    department_id=ops_dept.id if ops_dept else None,
                    position="Supervisor de Operaciones",
                    email="fernando.gomez@empresa.local",
                    hire_date=date(2023, 6, 10),
                    is_active=True
                ),
                Employee(
                    employee_code="EMP-004",
                    biometric_pin="104",
                    first_name="Mariana",
                    last_name="López",
                    document_id="0948291038",
                    department_id=ti_dept.id if ti_dept else None,
                    position="Analista de Sistemas",
                    email="mariana.lopez@empresa.local",
                    hire_date=date(2024, 2, 1),
                    is_active=True
                ),
                Employee(
                    employee_code="EMP-005",
                    biometric_pin="105",
                    first_name="Roberto",
                    last_name="Vaca",
                    document_id="0958192047",
                    department_id=ops_dept.id if ops_dept else None,
                    position="Operador Nocturno",
                    email="roberto.vaca@empresa.local",
                    hire_date=date(2024, 5, 1),
                    is_active=True
                )
            ]
            db.add_all(employees_data)
            db.commit()

            # Asignar Turnos
            emp1 = db.query(Employee).filter(Employee.employee_code == "EMP-001").first()
            emp2 = db.query(Employee).filter(Employee.employee_code == "EMP-002").first()
            emp3 = db.query(Employee).filter(Employee.employee_code == "EMP-003").first()
            emp4 = db.query(Employee).filter(Employee.employee_code == "EMP-004").first()
            emp5 = db.query(Employee).filter(Employee.employee_code == "EMP-005").first()

            assignments = [
                EmployeeShift(employee_id=emp1.id, shift_id=shift_office.id, effective_from=date(2026, 1, 1), days_of_week="1,2,3,4,5"),
                EmployeeShift(employee_id=emp2.id, shift_id=shift_office.id, effective_from=date(2026, 1, 1), days_of_week="1,2,3,4,5"),
                EmployeeShift(employee_id=emp3.id, shift_id=shift_office.id, effective_from=date(2026, 1, 1), days_of_week="1,2,3,4,5"),
                EmployeeShift(employee_id=emp4.id, shift_id=shift_office.id, effective_from=date(2026, 1, 1), days_of_week="1,2,3,4,5"),
                EmployeeShift(employee_id=emp5.id, shift_id=shift_night.id, effective_from=date(2026, 1, 1), days_of_week="1,2,3,4,5") # Nocturno
            ]
            db.add_all(assignments)
            db.commit()

            # Permiso para Mariana (EMP-004) en un día reciente
            yesterday = date.today() - timedelta(days=1)
            db.add(Leave(
                employee_id=emp4.id,
                leave_type="Médico",
                start_date=yesterday,
                end_date=yesterday,
                reason="Cita médica especialista",
                status="approved",
                approved_by="Gerencia RRHH"
            ))
            db.commit()

            # 5. Marcaciones Originales Realistas de Muestra (Últimos días)
            logger.info("Generando marcaciones de prueba para validar motor y reportes...")
            base_date = date.today() - timedelta(days=3)
            raw_punches = []

            for day_offset in range(4): # 4 días
                d = base_date + timedelta(days=day_offset)
                if d.isoweekday() > 5:
                    continue # Fin de semana

                # EMP-001 (Puntual + Horas Extras)
                raw_punches.append(AttendanceRaw(
                    device_id=device.id, user_pin="101", employee_id=emp1.id,
                    timestamp=datetime.combine(d, time(7, 54, 12)), punch_state=0, verify_type=15, source="pull_zkteco"
                ))
                raw_punches.append(AttendanceRaw(
                    device_id=device.id, user_pin="101", employee_id=emp1.id,
                    timestamp=datetime.combine(d, time(18, 30, 45)), punch_state=1, verify_type=15, source="pull_zkteco"
                ))

                # EMP-002 (Atraso de 22 minutos el día 1, puntual el resto)
                entry_hour = 8
                entry_min = 27 if day_offset == 1 else 3
                raw_punches.append(AttendanceRaw(
                    device_id=device.id, user_pin="102", employee_id=emp2.id,
                    timestamp=datetime.combine(d, time(entry_hour, entry_min, 5)), punch_state=0, verify_type=15, source="push_adms"
                ))
                raw_punches.append(AttendanceRaw(
                    device_id=device.id, user_pin="102", employee_id=emp2.id,
                    timestamp=datetime.combine(d, time(17, 2, 10)), punch_state=1, verify_type=15, source="push_adms"
                ))

                # EMP-003 (Salida anticipada o marcación incompleta el día 2)
                if day_offset == 2:
                    # Marcación incompleta (Missing Punch: entró pero olvidó marcar salida)
                    raw_punches.append(AttendanceRaw(
                        device_id=device.id, user_pin="103", employee_id=emp3.id,
                        timestamp=datetime.combine(d, time(7, 58, 0)), punch_state=0, verify_type=15, source="pull_zkteco"
                    ))
                else:
                    raw_punches.append(AttendanceRaw(
                        device_id=device.id, user_pin="103", employee_id=emp3.id,
                        timestamp=datetime.combine(d, time(7, 55, 0)), punch_state=0, verify_type=15, source="pull_zkteco"
                    ))
                    raw_punches.append(AttendanceRaw(
                        device_id=device.id, user_pin="103", employee_id=emp3.id,
                        timestamp=datetime.combine(d, time(16, 40, 0)), punch_state=1, verify_type=15, source="pull_zkteco"
                    ))

                # EMP-005 (Turno Nocturno 22:00 a 06:00 del día siguiente)
                raw_punches.append(AttendanceRaw(
                    device_id=device.id, user_pin="105", employee_id=emp5.id,
                    timestamp=datetime.combine(d, time(21, 52, 10)), punch_state=0, verify_type=15, source="pull_zkteco"
                ))
                raw_punches.append(AttendanceRaw(
                    device_id=device.id, user_pin="105", employee_id=emp5.id,
                    timestamp=datetime.combine(d + timedelta(days=1), time(6, 4, 30)), punch_state=1, verify_type=15, source="pull_zkteco"
                ))

            db.add_all(raw_punches)
            db.commit()

            # Ejecutar el cálculo de asistencia para que el usuario vea datos reales
            logger.info("Ejecutando motor de asistencia para los datos de prueba...")
            AttendanceCalculationEngine.calculate_range(
                db=db,
                start_date=base_date,
                end_date=date.today()
            )
            logger.info("Datos de demostración y cálculo inicial completados exitosamente.")

    finally:
        db.close()

if __name__ == "__main__":
    seed()
