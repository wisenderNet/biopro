import pytest
from datetime import date, datetime, time
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models.department import Department
from app.models.shift import Shift
from app.models.employee import Employee
from app.models.attendance_record import AttendanceProcessed, AttendanceCorrection
from app.models.attendance_raw import AttendanceRaw
from app.models.shift import EmployeeShift
from app.services.report_generator import ReportGeneratorService

@pytest.fixture
def test_db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)
    session = Session()

    dept = Department(code="TI", name="Tecnología")
    session.add(dept)
    session.flush()

    emp = Employee(
        employee_code="EMP-001",
        biometric_pin="101",
        first_name="Carlos",
        last_name="Mendoza",
        department_id=dept.id,
        is_active=True
    )
    session.add(emp)
    session.flush()

    shift = Shift(code="STD", name="Estándar", entry_time=time(8, 0), exit_time=time(17, 0))
    session.add(shift)
    session.flush()

    # Desde v1.0.5 el reporte recalcula desde las marcaciones crudas: el dato de prueba es la marcación
    session.add(EmployeeShift(employee_id=emp.id, shift_id=shift.id, effective_from=date(2026, 1, 1),
                              days_of_week="1,2,3,4,5"))
    session.add(AttendanceRaw(user_pin="101", employee_id=emp.id, timestamp=datetime(2026, 10, 15, 8, 0, 0), punch_state=0))
    session.add(AttendanceRaw(user_pin="101", employee_id=emp.id, timestamp=datetime(2026, 10, 15, 17, 0, 0), punch_state=1))
    session.commit()

    yield session
    session.close()

def test_report_data_generation(test_db):
    """Verifica la generación de datos estructurados para reportes."""
    report_data = ReportGeneratorService.get_report_data(
        db=test_db,
        report_type="diario",
        start_date=date(2026, 10, 1),
        end_date=date(2026, 10, 31)
    )

    # Una fila por día del mes (incluye ausencias y descansos) y el 15 recalculado desde sus marcaciones
    assert report_data["total_records"] == 31
    row15 = next(r for r in report_data["rows"] if r[0] == "2026-10-15")
    assert "Carlos" in row15[2] and row15[-1] == "PRESENT"
    assert len(report_data["headers"]) > 5

def test_inactive_employee_excluded_from_reports(test_db):
    """Verifica que los empleados inactivos no aparezcan en los reportes."""
    dept = test_db.query(Department).first()
    shift = test_db.query(Shift).first()

    # Empleado inactivo
    emp_inactive = Employee(
        employee_code="EMP-999",
        biometric_pin="999",
        first_name="Juan",
        last_name="Inactivo",
        department_id=dept.id,
        is_active=False
    )
    test_db.add(emp_inactive)
    test_db.flush()

    rec_inactive = AttendanceProcessed(
        employee_id=emp_inactive.id,
        date=date(2026, 10, 20),
        shift_id=shift.id,
        first_check_in=datetime(2026, 10, 20, 8, 0, 0),
        last_check_out=datetime(2026, 10, 20, 17, 0, 0),
        total_worked_minutes=480,
        regular_minutes=480,
        status="present"
    )
    test_db.add(rec_inactive)
    test_db.commit()

    report_data = ReportGeneratorService.get_report_data(
        db=test_db,
        report_type="diario",
        start_date=date(2026, 10, 1),
        end_date=date(2026, 10, 31)
    )
    # Solo Carlos (activo) debe estar presente, no Juan Inactivo
    assert report_data["total_records"] == 31
    assert "Juan" not in str(report_data["rows"])

def test_excel_export_bytes(test_db):
    """Verifica que el servicio de Excel genere un flujo binario válido."""
    report_data = ReportGeneratorService.get_report_data(
        db=test_db,
        report_type="diario",
        start_date=date(2026, 10, 1),
        end_date=date(2026, 10, 31)
    )
    stream = ReportGeneratorService.export_to_excel(report_data)
    bytes_data = stream.getvalue()

    assert len(bytes_data) > 1000
    # Los archivos XLSX comienzan con la firma PK zip (0x50 0x4B)
    assert bytes_data[:2] == b'PK'

def test_pdf_export_bytes(test_db):
    """Verifica que el servicio de PDF genere un documento PDF válido."""
    report_data = ReportGeneratorService.get_report_data(
        db=test_db,
        report_type="diario",
        start_date=date(2026, 10, 1),
        end_date=date(2026, 10, 31)
    )
    stream = ReportGeneratorService.export_to_pdf(report_data)
    bytes_data = stream.getvalue()

    assert len(bytes_data) > 1000
    # Encabezado PDF estándar (%PDF-)
    assert bytes_data[:5] == b'%PDF-'

def test_overtime_25_consolidated_into_50_and_excel_summary(test_db):
    """Verifica que las horas al 25% se trasladen a la columna de 50% y que Excel genere la fila Total HE con fondo amarillo."""
    from openpyxl import load_workbook
    emp = test_db.query(Employee).first()
    shift = test_db.query(Shift).first()

    # Añadir registros con sobretiempo al 25% y 100%
    rec1 = AttendanceProcessed(
        employee_id=emp.id,
        date=date(2026, 10, 16),
        shift_id=shift.id,
        first_check_in=datetime(2026, 10, 16, 8, 0, 0),
        last_check_out=datetime(2026, 10, 16, 20, 0, 0),
        total_worked_minutes=660,
        regular_minutes=480,
        overtime_25_minutes=180, # 3.0 hrs al 25% (deben pasar al 50%)
        overtime_50_minutes=0,
        overtime_100_minutes=0,
        status="present"
    )
    rec2 = AttendanceProcessed(
        employee_id=emp.id,
        date=date(2026, 10, 17),
        shift_id=shift.id,
        first_check_in=datetime(2026, 10, 17, 8, 0, 0),
        last_check_out=datetime(2026, 10, 17, 19, 0, 0),
        total_worked_minutes=600,
        regular_minutes=480,
        overtime_25_minutes=60,  # 1.0 hr al 25%
        overtime_50_minutes=60,  # 1.0 hr al 50% -> total al 50% debe ser 2.0 hrs
        overtime_100_minutes=120, # 2.0 hrs al 100%
        status="present"
    )
    test_db.add_all([rec1, rec2])
    test_db.flush()
    # Minutos ajustados a mano por un supervisor: el recálculo del reporte los conserva tal cual
    for r in (rec1, rec2):
        r.is_manually_corrected = True
        test_db.add(AttendanceCorrection(attendance_processed_id=r.id, field_changed="overtime_25_minutes",
                                         old_value="0", new_value=str(r.overtime_25_minutes), reason="prueba"))
    test_db.commit()

    report_data = ReportGeneratorService.get_report_data(
        db=test_db,
        report_type="diario",
        start_date=date(2026, 10, 16),
        end_date=date(2026, 10, 17),
        employee_id=emp.id
    )

    headers = report_data["headers"]
    idx_25 = headers.index("Ext 25%")
    idx_50 = headers.index("Ext 50%")
    idx_100 = headers.index("Ext 100%")

    # Comprobar fila 1: 3.0 hrs de 25% ahora deben estar en la columna 50% y 25% debe ser '-'
    row1 = report_data["rows"][0]
    assert row1[idx_25] == "-"
    assert row1[idx_50] == "3.0 hrs"

    # Comprobar fila 2: 1h de 25% + 1h de 50% = 2.0 hrs en 50%
    row2 = report_data["rows"][1]
    assert row2[idx_25] == "-"
    assert row2[idx_50] == "2.0 hrs"
    assert row2[idx_100] == "2.0 hrs"

    # Verificar generación de Excel con fila de resumen "Total HE"
    stream = ReportGeneratorService.export_to_excel(report_data)
    wb = load_workbook(stream)
    ws = wb.active

    # La fila 4 son encabezados, fila 5 es rec1, fila 6 es rec2, fila 7 es la fila resumen "Total HE"
    summary_row = 7
    idx_normal = headers.index("Horas Normal") + 1
    idx_tot = headers.index("Total Horas") + 1

    assert ws.cell(row=summary_row, column=idx_normal).value == "Total HE"
    # Ext 25% debe ser 0
    assert ws.cell(row=summary_row, column=idx_25 + 1).value == 0
    # Ext 50% debe ser 3.0 + 2.0 = 5.0 (o 5)
    assert ws.cell(row=summary_row, column=idx_50 + 1).value in (5, 5.0)
    # Ext 100% debe ser 2.0 (o 2)
    assert ws.cell(row=summary_row, column=idx_100 + 1).value in (2, 2.0)
    # Total Horas debe ser 5 + 2 = 7.0 (o 7)
    tot_cell = ws.cell(row=summary_row, column=idx_tot)
    assert tot_cell.value in (7, 7.0)

    # Verificar resaltado amarillo en la celda de gran total
    assert tot_cell.fill.start_color.rgb == "00FFFF00" or tot_cell.fill.start_color.rgb == "FFFF00"

def test_report_day_of_week_and_no_employee_code(test_db):
    """Verifica que los reportes no contengan la columna 'Código' y que contengan 'Día' con el día de la semana en español según la fecha."""
    # 1. Reporte Diario
    rep_diario = ReportGeneratorService.get_report_data(
        db=test_db,
        report_type="diario",
        start_date=date(2026, 10, 15),
        end_date=date(2026, 10, 15)
    )
    headers_diario = rep_diario["headers"]
    assert "Código" not in headers_diario
    assert "Día" in headers_diario
    assert headers_diario[0] == "Fecha"
    assert headers_diario[1] == "Día"
    assert headers_diario[2] == "Empleado"
    
    row_diario = rep_diario["rows"][0]
    assert row_diario[0] == "2026-10-15"
    assert row_diario[1] == "Jueves" # 2026-10-15 fue Jueves
    assert "Mendoza, Carlos" in row_diario[2]

    # 2. Reporte Mensual por Empleado
    rep_mensual = ReportGeneratorService.get_report_data(
        db=test_db,
        report_type="mensual_empleado",
        start_date=date(2026, 10, 15),
        end_date=date(2026, 10, 15)
    )
    headers_mensual = rep_mensual["headers"]
    assert "Código" not in headers_mensual
    assert "Día" in headers_mensual
    assert headers_mensual[0] == "Fecha"
    assert headers_mensual[1] == "Día"
    row_mensual = rep_mensual["rows"][0]
    assert row_mensual[0] == "2026-10-15"
    assert row_mensual[1] == "Jueves"

    # 3. Reporte Horas Trabajadas
    rep_horas = ReportGeneratorService.get_report_data(
        db=test_db,
        report_type="horas_trabajadas",
        start_date=date(2026, 10, 1),
        end_date=date(2026, 10, 31)
    )
    headers_horas = rep_horas["headers"]
    assert "Código" not in headers_horas
    assert headers_horas[0] == "Empleado"

def test_incomplete_days_highlighted_in_excel(test_db):
    """Verifica que los días incompletos (solo una marcada) se resalten en color ámbar en Excel."""
    from openpyxl import load_workbook
    emp = test_db.query(Employee).first()
    shift = test_db.query(Shift).first()

    # Agregar registro incompleto (solo entrada, sin salida)
    rec_inc = AttendanceProcessed(
        employee_id=emp.id,
        date=date(2026, 10, 22),
        shift_id=shift.id,
        first_check_in=datetime(2026, 10, 22, 8, 5, 0),
        last_check_out=None, # Falta salida
        total_worked_minutes=0,
        regular_minutes=0,
        late_minutes=5,
        status="missing_punch",
        is_manually_corrected=True
    )
    test_db.add(rec_inc)
    test_db.commit()

    report_data = ReportGeneratorService.get_report_data(
        db=test_db,
        report_type="diario",
        start_date=date(2026, 10, 22),
        end_date=date(2026, 10, 22)
    )

    stream = ReportGeneratorService.export_to_excel(report_data)
    wb = load_workbook(stream)
    ws = wb.active

    # La fila 5 es el registro incompleto
    inc_cell = ws.cell(row=5, column=1)
    assert inc_cell.fill.start_color.rgb in ("00FEF3C7", "FEF3C7")



