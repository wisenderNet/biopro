"""
Pruebas de regresión de la versión 1.0.0: cada prueba reproduce un bug de la auditoría
del 2026-12-07 y verifica que quedó corregido.
"""
import io
import os
from datetime import datetime, date, time, timedelta
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.database import Base, get_db
from app.main import app
from app.models.attendance_raw import AttendanceRaw
from app.models.attendance_record import AttendanceProcessed
from app.models.company_setting import CompanySetting
from app.models.employee import Employee
from app.models.holiday import Holiday
from app.models.leave import Leave
from app.models.payroll_period import PayrollPeriod
from app.models.shift import Shift, EmployeeShift
from app.models.user import User
from app.services.attendance_engine import AttendanceCalculationEngine as Engine
from app.services.auth_service import AuthService, LoginThrottle
from app.services.report_generator import ReportGeneratorService as Reports


# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------
@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


@pytest.fixture
def client(db):
    def _get_db():
        yield db
    app.dependency_overrides[get_db] = _get_db
    LoginThrottle.clear_all()
    yield TestClient(app)
    app.dependency_overrides.clear()
    LoginThrottle.clear_all()


def make_user(db, username="admin", role="admin", modules="all", password="clave-segura-123"):
    u = User(username=username, hashed_password=AuthService.get_password_hash(password), full_name=username.title(),
             role=role, allowed_modules=modules, is_active=True)
    db.add(u)
    db.commit()
    return u


def auth(user):
    return {"Authorization": f"Bearer {AuthService.create_access_token({'sub': user.username})}"}


def rotation_shifts(db):
    day = Shift(code="DIURNO_12H", name="Diurno 12h", entry_time=time(8), exit_time=time(20),
                has_break=True, break_duration_minutes=30, expected_work_minutes=480)
    night = Shift(code="NOCTURNO_12H", name="Nocturno 12h", entry_time=time(20), exit_time=time(8),
                  is_overnight=True, has_break=True, break_duration_minutes=30, expected_work_minutes=480)
    db.add_all([day, night])
    db.flush()
    return day, night


def employee(db, pin="10", gen100=False, first="Ana", last="Pérez"):
    e = Employee(employee_code=f"E-{pin}", biometric_pin=pin, first_name=first, last_name=last,
                 is_active=True, generates_holiday_overtime=gen100)
    db.add(e)
    db.flush()
    return e


def punch(db, emp, dt, state=0):
    db.add(AttendanceRaw(user_pin=emp.biometric_pin, employee_id=emp.id, timestamp=dt, punch_state=state))


def record(db, emp, d):
    return db.query(AttendanceProcessed).filter_by(employee_id=emp.id, date=d).one()


# ---------------------------------------------------------------------------
# P0 — Críticos
# ---------------------------------------------------------------------------
def test_p0_1_pdf_export_with_logo_configured(db):
    cfg = CompanySetting.get_settings(db)
    logo_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "static", "uploads", "branding")
    os.makedirs(logo_dir, exist_ok=True)
    logo = os.path.join(logo_dir, "test_logo_regression.png")
    from PIL import Image as PILImage
    PILImage.new("RGB", (40, 20), "navy").save(logo)
    try:
        cfg.logo_url = "/static/uploads/branding/test_logo_regression.png"
        db.commit()
        data = Reports.get_report_data(db, "diario", date(2026, 12, 1), date(2026, 12, 2))
        pdf = Reports.export_to_pdf(data)
        assert pdf.getvalue().startswith(b"%PDF")
    finally:
        os.remove(logo)


def test_p0_2_backup_file_is_kept_on_disk(tmp_path, db):
    from app.config import settings
    from app.services.backup_service import BackupService

    def fake_dump(cmd, env=None, capture_output=True, text=True):
        target = [c for c in cmd if c.startswith("--file=")][0].split("=", 1)[1]
        with open(target, "wb") as f:
            f.write(b"PGDMP-test")
        class R:
            returncode = 0
            stderr = ""
        return R()

    with patch.object(settings, "BACKUP_DIR", str(tmp_path)), \
            patch("app.services.backup_service.subprocess.run", side_effect=fake_dump):
        res = BackupService.run_full_backup_pipeline(db, trigger_source="test")
        assert res["status"] == "success"
        assert os.path.exists(os.path.join(tmp_path, res["filename"]))
        assert [f["filename"] for f in BackupService.list_backup_files()] == [res["filename"]]


def test_p0_3_replacing_shift_does_not_rewrite_history(db):
    ofi = Shift(code="OFI", name="Oficina", entry_time=time(8), exit_time=time(17), expected_work_minutes=480)
    tarde = Shift(code="TARDE", name="Tarde", entry_time=time(14), exit_time=time(22), expected_work_minutes=480)
    db.add_all([ofi, tarde])
    db.flush()
    emp = employee(db)
    db.add(EmployeeShift(employee_id=emp.id, shift_id=ofi.id, effective_from=date(2026, 1, 1)))
    punch(db, emp, datetime(2026, 11, 10, 8, 0))
    punch(db, emp, datetime(2026, 11, 10, 17, 0))
    db.commit()
    Engine.process_day(db, emp, date(2026, 11, 10))

    from app.services.shift_assignment import assign_shift
    assign_shift(db, emp.id, tarde.id, date(2026, 12, 1), replace_previous=True)
    db.commit()

    Reports.get_report_data(db, "diario", date(2026, 11, 1), date(2026, 11, 30))
    Engine.calculate_range(db, date(2026, 11, 10), date(2026, 11, 10))
    db.expire_all()
    r = record(db, emp, date(2026, 11, 10))
    assert r.shift.code == "OFI"
    assert r.status == "present" and r.late_minutes == 0 and r.regular_minutes == 480
    # Y el turno nuevo sí rige desde su fecha
    shift, _ = Engine._select_shift(db, emp.id, date(2026, 12, 2))
    assert shift.code == "TARDE"


def test_p0_3_legacy_deactivated_assignments_are_restored_by_migration(db):
    from app.migrations import _restore_shift_history
    ofi = Shift(code="OFI", name="Oficina", entry_time=time(8), exit_time=time(17))
    tarde = Shift(code="TARDE", name="Tarde", entry_time=time(14), exit_time=time(22))
    db.add_all([ofi, tarde])
    db.flush()
    emp = employee(db)
    old = EmployeeShift(employee_id=emp.id, shift_id=ofi.id, effective_from=date(2026, 1, 1), is_active=False)
    new = EmployeeShift(employee_id=emp.id, shift_id=tarde.id, effective_from=date(2026, 12, 1), is_active=True)
    db.add_all([old, new])
    db.commit()
    _restore_shift_history(db.get_bind())
    db.expire_all()
    old = db.get(EmployeeShift, old.id)
    assert old.is_active is True and old.effective_to == date(2026, 11, 30)


def test_p0_4_night_rotation_mid_range_is_not_a_fake_day_shift(db):
    day, night = rotation_shifts(db)
    emp = employee(db)
    for s in (day, night):
        db.add(EmployeeShift(employee_id=emp.id, shift_id=s.id, effective_from=date(2026, 1, 1), days_of_week="1,2,3,4,5,6,7"))
    punch(db, emp, datetime(2026, 12, 7, 19, 55))
    punch(db, emp, datetime(2026, 12, 8, 8, 3))
    punch(db, emp, datetime(2026, 12, 8, 19, 58))
    punch(db, emp, datetime(2026, 12, 9, 8, 1))
    db.commit()

    Engine.calculate_range(db, date(2026, 12, 8), date(2026, 12, 8))  # sin calcular el lunes antes
    r = record(db, emp, date(2026, 12, 8))
    assert r.shift.code == "NOCTURNO_12H"
    assert r.first_check_in == datetime(2026, 12, 8, 19, 58)
    assert r.last_check_out == datetime(2026, 12, 9, 8, 1)


def test_p0_5_month_end_night_shift_is_completed_next_day(db):
    day, night = rotation_shifts(db)
    emp = employee(db)
    db.add(EmployeeShift(employee_id=emp.id, shift_id=night.id, effective_from=date(2026, 1, 1), days_of_week="1,2,3,4,5,6,7"))
    punch(db, emp, datetime(2026, 11, 30, 19, 58))
    db.commit()
    Engine.calculate_range(db, date(2026, 11, 30), date(2026, 11, 30))
    assert record(db, emp, date(2026, 11, 30)).status == "missing_punch"

    punch(db, emp, datetime(2026, 12, 1, 8, 2))
    db.commit()
    Engine.calculate_range(db, date(2026, 12, 1), date(2026, 12, 1))
    db.expire_all()
    r = record(db, emp, date(2026, 11, 30))
    assert r.status == "present"
    assert r.last_check_out == datetime(2026, 12, 1, 8, 2)


def test_p0_5_calculate_for_new_punches_includes_previous_day(db):
    day, night = rotation_shifts(db)
    emp = employee(db)
    db.add(EmployeeShift(employee_id=emp.id, shift_id=night.id, effective_from=date(2026, 1, 1), days_of_week="1,2,3,4,5,6,7"))
    punch(db, emp, datetime(2026, 12, 3, 20, 0))
    punch(db, emp, datetime(2026, 12, 4, 8, 0))
    db.commit()
    Engine.calculate_for_punches(db, {emp.biometric_pin: {date(2026, 12, 4)}})
    assert record(db, emp, date(2026, 12, 3)).status == "present"


# ---------------------------------------------------------------------------
# P1 — Motor
# ---------------------------------------------------------------------------
def test_p1_1_leave_clears_previous_minutes(db):
    day, _ = rotation_shifts(db)
    emp = employee(db)
    db.add(EmployeeShift(employee_id=emp.id, shift_id=day.id, effective_from=date(2026, 1, 1)))
    punch(db, emp, datetime(2026, 12, 2, 8, 0))
    punch(db, emp, datetime(2026, 12, 2, 21, 0))
    db.commit()
    Engine.process_day(db, emp, date(2026, 12, 2))
    db.add(Leave(employee_id=emp.id, leave_type="vacaciones", start_date=date(2026, 12, 2), end_date=date(2026, 12, 2)))
    db.commit()
    r = Engine.process_day(db, emp, date(2026, 12, 2))
    assert r.status == "leave"
    assert r.regular_minutes == 0 and r.overtime_25_minutes == 0 and r.total_worked_minutes == 0


def test_p1_2_no_late_minutes_on_unscheduled_day(db):
    ofi = Shift(code="OFI", name="Oficina", entry_time=time(8), exit_time=time(17))
    db.add(ofi)
    db.flush()
    emp = employee(db)
    db.add(EmployeeShift(employee_id=emp.id, shift_id=ofi.id, effective_from=date(2026, 1, 1), days_of_week="1,2,3,4,5"))
    punch(db, emp, datetime(2026, 12, 5, 10, 0))
    punch(db, emp, datetime(2026, 12, 5, 14, 0))
    db.commit()
    r = Engine.process_day(db, emp, date(2026, 12, 5))
    assert r.late_minutes == 0 and r.early_departure_minutes == 0
    assert r.day_type == "weekend"


def test_p1_3_planta_weekend_note_matches_rule(db):
    pl = Shift(code="jornada_diurna_planta", name="Jornada Diurna Planta", entry_time=time(8), exit_time=time(17))
    db.add(pl)
    db.flush()
    emp = employee(db, gen100=False)
    db.add(EmployeeShift(employee_id=emp.id, shift_id=pl.id, effective_from=date(2026, 1, 1), days_of_week="1,2,3,4,5,6,7"))
    punch(db, emp, datetime(2026, 12, 5, 8, 0))
    punch(db, emp, datetime(2026, 12, 5, 17, 0))
    db.commit()
    r = Engine.process_day(db, emp, date(2026, 12, 5))
    assert "8h Base" in r.notes and "100% Horas Extras" not in r.notes


def test_p1_4_overnight_flag_forced_when_exit_before_entry(db, client):
    admin = make_user(db)
    res = client.post("/api/shifts", headers=auth(admin), json={
        "code": "NOC", "name": "Noche", "entry_time": "20:00:00", "exit_time": "08:00:00", "is_overnight": False
    })
    assert res.status_code == 200
    assert res.json()["is_overnight"] is True


def test_p1_5_manual_correction_uses_same_rules_as_engine(db):
    pl = Shift(code="jornada_diurna_planta", name="Jornada Diurna Planta", entry_time=time(8), exit_time=time(17))
    db.add(pl)
    db.flush()
    emp = employee(db, gen100=True)
    db.add(EmployeeShift(employee_id=emp.id, shift_id=pl.id, effective_from=date(2026, 1, 1), days_of_week="1,2,3,4,5,6,7"))
    punch(db, emp, datetime(2026, 12, 5, 8, 0))
    db.commit()
    rec = Engine.process_day(db, emp, date(2026, 12, 5))
    assert rec.status == "missing_punch"
    rec = Engine.apply_manual_punch_correction(db, rec, new_check_out=datetime(2026, 12, 5, 17, 0), reason="olvido")
    assert rec.status == "present"
    assert rec.overtime_100_minutes == rec.total_worked_minutes and rec.regular_minutes == 0

    with pytest.raises(ValueError):
        Engine.apply_manual_punch_correction(db, rec, new_check_out=datetime(2026, 12, 5, 7, 0), reason="error")


def test_p1_6_correction_rejects_unknown_fields_and_edits_reported_columns(db, client):
    admin = make_user(db)
    ofi = Shift(code="OFI", name="Oficina", entry_time=time(8), exit_time=time(17))
    db.add(ofi)
    db.flush()
    emp = employee(db)
    rec = AttendanceProcessed(employee_id=emp.id, date=date(2026, 12, 2), shift_id=ofi.id, status="present")
    db.add(rec)
    db.commit()
    res = client.post("/api/attendance/correct", headers=auth(admin), json={
        "attendance_processed_id": rec.id, "field_changed": "employee_id", "new_value": "999", "reason": "x"})
    assert res.status_code == 400
    res = client.post("/api/attendance/correct", headers=auth(admin), json={
        "attendance_processed_id": rec.id, "field_changed": "overtime_50_minutes", "new_value": "90", "reason": "autorizado"})
    assert res.status_code == 200
    assert res.json()["overtime_50_minutes"] == 90 and res.json()["is_manually_corrected"] is True
    res = client.post("/api/attendance/correct", headers=auth(admin), json={
        "attendance_processed_id": rec.id, "field_changed": "late_minutes", "new_value": "abc", "reason": "x"})
    assert res.status_code == 400


def test_p1_7_report_does_not_recalculate_correct_records(db):
    day, _ = rotation_shifts(db)
    emp = employee(db, gen100=True)
    db.add(EmployeeShift(employee_id=emp.id, shift_id=day.id, effective_from=date(2026, 1, 1), days_of_week="1,2,3,4,5,6,7"))
    db.add(Holiday(name="Navidad", date=date(2026, 12, 25)))
    punch(db, emp, datetime(2026, 12, 25, 9, 0))
    punch(db, emp, datetime(2026, 12, 25, 18, 0))
    db.commit()
    Engine.process_day(db, emp, date(2026, 12, 25))
    for _ in range(3):
        assert Engine.sync_range_calculations_if_needed(db, date(2026, 12, 1), date(2026, 12, 31)) == 0


def test_closed_payroll_period_is_never_recalculated_or_corrected(db, client):
    admin = make_user(db)
    ofi = Shift(code="OFI", name="Oficina", entry_time=time(8), exit_time=time(17))
    db.add(ofi)
    db.flush()
    emp = employee(db)
    db.add(EmployeeShift(employee_id=emp.id, shift_id=ofi.id, effective_from=date(2026, 1, 1)))
    punch(db, emp, datetime(2026, 11, 10, 8, 0))
    punch(db, emp, datetime(2026, 11, 10, 17, 0))
    db.commit()
    Engine.process_day(db, emp, date(2026, 11, 10))
    res = client.post("/api/attendance/periods", headers=auth(admin),
                      json={"name": "Noviembre 2026", "start_date": "2026-11-01", "end_date": "2026-11-30"})
    assert res.status_code == 200
    ofi.entry_time = time(7)  # cambio posterior del horario
    db.commit()
    Engine.calculate_range(db, date(2026, 11, 10), date(2026, 11, 10))
    assert record(db, emp, date(2026, 11, 10)).late_minutes == 0
    rec = record(db, emp, date(2026, 11, 10))
    res = client.post("/api/attendance/correct", headers=auth(admin), json={
        "attendance_processed_id": rec.id, "field_changed": "status", "new_value": "absent", "reason": "x"})
    assert res.status_code == 409


# ---------------------------------------------------------------------------
# P1 — Reportes, sincronización y escritura en BioAccess
# ---------------------------------------------------------------------------
def test_p1_15_pdf_with_special_characters(db):
    ofi = Shift(code="OFI", name="Oficina <Central> & Planta", entry_time=time(8), exit_time=time(17))
    db.add(ofi)
    db.flush()
    emp = employee(db, first="Ana <b", last="Pérez & Hijos")
    db.add(EmployeeShift(employee_id=emp.id, shift_id=ofi.id, effective_from=date(2026, 1, 1)))
    punch(db, emp, datetime(2026, 12, 1, 8, 0))
    punch(db, emp, datetime(2026, 12, 1, 17, 0))
    db.commit()
    Engine.process_day(db, emp, date(2026, 12, 1))
    pdf = Reports.export_to_pdf(Reports.get_report_data(db, "diario", date(2026, 12, 1), date(2026, 12, 1)))
    assert pdf.getvalue().startswith(b"%PDF")


def test_excel_total_he_uses_exact_minutes(db):
    from openpyxl import load_workbook
    ofi = Shift(code="OFI", name="Oficina", entry_time=time(8), exit_time=time(16), has_break=False, expected_work_minutes=480)
    db.add(ofi)
    db.flush()
    emp = employee(db)
    db.add(EmployeeShift(employee_id=emp.id, shift_id=ofi.id, effective_from=date(2026, 1, 1), days_of_week="1,2,3,4,5"))
    # 10 días con 8 h + 4 min extra = 40 min reales (0,67 h). Sumando "0.1 hrs" por fila daría 1.0 h.
    d = date(2026, 11, 2)
    days = 0
    while days < 10:
        if d.isoweekday() <= 5:
            punch(db, emp, datetime.combine(d, time(8, 0)))
            punch(db, emp, datetime.combine(d, time(16, 4)))
            days += 1
        d += timedelta(days=1)
    db.commit()
    Engine.calculate_range(db, date(2026, 11, 2), d)
    data = Reports.get_report_data(db, "diario", date(2026, 11, 2), d)
    ws = load_workbook(Reports.export_to_excel(data)).active
    values = [c.value for row in ws.iter_rows() for c in row]
    assert 0.67 in values


def test_marcaciones_report_includes_unassigned_pins(db):
    db.add(AttendanceRaw(user_pin="555", timestamp=datetime(2026, 12, 1, 8, 0), punch_state=0))
    db.commit()
    data = Reports.get_report_data(db, "marcaciones_detalladas", date(2026, 12, 1), date(2026, 12, 1))
    assert any("PIN 555" in str(r[2]) for r in data["rows"])


def test_bioaccess_push_sanitizes_names_and_keeps_privilege():
    from app.services.two_way_sync import TwoWaySyncService, sanitize_device_text, sanitize_pin
    assert sanitize_device_text("Ana\tPérez\r\nDATA DELETE user Pin=1") == "Ana Pérez DATA DELETE user Pin=1"
    with pytest.raises(ValueError):
        sanitize_pin("5\tName=x")

    executed = []

    class Cur:
        rowcount = 1
        def execute(self, sql, params=None):
            executed.append((sql, params))
        def fetchone(self):
            last = executed[-1][0]
            if "MAX(id)" in last:
                return (41,)
            return None
        def close(self):
            pass

    class Conn:
        def cursor(self):
            return Cur()
        def commit(self):
            pass
        def rollback(self):
            pass
        def close(self):
            pass

    with patch("app.services.two_way_sync.get_bioaccess_db_conn", return_value=Conn()), \
            patch("app.services.two_way_sync.get_bioaccess_redis_client", side_effect=RuntimeError("sin redis")):
        res = TwoWaySyncService._push_to_bioaccess_db("7", "Ana\tMaria", "Pérez\r\nX", "SN1")
    devcmd = [p for s, p in executed if "INSERT INTO adms_devcmd" in s][0]
    content = devcmd[3]
    assert "Privilege=0" not in content
    assert "\r\n" == content[-2:] and content.count("\r\n") == 1
    assert "Name=Ana Maria Pérez X" in content
    assert res["ok"] is True
    assert any("pg_advisory_xact_lock" in s for s, _ in executed)


def test_bioaccess_import_does_not_crash_on_code_collision(db):
    from app.services.biometric_import_service import BiometricImportService
    db.add(Employee(employee_code="EMP-0008", biometric_pin="7", first_name="Local", last_name="Siete", is_active=True))
    db.commit()

    class Cur:
        def __init__(self):
            self.rows = []
        def execute(self, sql, params=None):
            if "att_transaction" in sql:
                self.rows = [("8", datetime(2026, 12, 1, 8, 0), 0, 15)]
            elif "auth_department" in sql:
                self.rows = []
            elif "pers_biotemplate" in sql:
                self.rows = []
            elif "FROM pers_person" in sql:
                self.rows = [(1, "8", "Nuevo", "Ocho", None, None, None, None, None, None, 0, None)]
            else:
                self.rows = []
        def fetchall(self):
            return self.rows
        def close(self):
            pass

    class Conn:
        def cursor(self):
            return Cur()
        def rollback(self):
            pass
        def close(self):
            pass

    with patch("app.services.biometric_import_service.psycopg2.connect", return_value=Conn()):
        res = BiometricImportService.sync_from_biometric(db)
    nuevo = db.query(Employee).filter_by(biometric_pin="8").one()
    assert nuevo.employee_code == "EMP-0008-2"
    assert res["punches_synced"] == 1


# ---------------------------------------------------------------------------
# Seguridad
# ---------------------------------------------------------------------------
def test_s1_roles_are_validated_and_supervisor_is_kept(db, client):
    admin = make_user(db)
    res = client.post("/api/auth/users", headers=auth(admin), json={
        "username": "sup", "full_name": "Sup", "password": "clave-segura-123", "role": "supervisor",
        "allowed_modules": "attendance,reports"})
    assert res.status_code == 200
    assert res.json()["role"] == "supervisor" and res.json()["allowed_modules"] == "attendance,reports"

    res = client.post("/api/auth/users", headers=auth(admin), json={
        "username": "sinmod", "full_name": "Sin", "password": "clave-segura-123"})
    assert res.json()["allowed_modules"] == "dashboard" and res.json()["role"] == "operator"

    uid = res.json()["id"]
    assert client.put(f"/api/auth/users/{uid}", headers=auth(admin), json={"role": "superroot"}).status_code == 422
    assert client.post("/api/auth/users", headers=auth(admin), json={
        "username": "corta", "full_name": "C", "password": "1234"}).status_code == 400


def test_s1_operator_is_read_only(db, client):
    op = make_user(db, "op", role="operator", modules="employees")
    assert client.get("/api/employees", headers=auth(op)).status_code == 200
    res = client.post("/api/employees", headers=auth(op), json={"first_name": "X", "last_name": "Y"})
    assert res.status_code == 403


def test_s6_login_lockout(db, client):
    make_user(db, "admin")
    for _ in range(5):
        assert client.post("/api/auth/login", json={"username": "admin", "password": "mala"}).status_code == 401
    assert client.post("/api/auth/login", json={"username": "admin", "password": "clave-segura-123"}).status_code == 429


def test_s3_session_cookie_is_httponly(db, client):
    make_user(db, "admin")
    res = client.post("/api/auth/login", json={"username": "admin", "password": "clave-segura-123"})
    cookie = res.headers.get("set-cookie", "").lower()
    assert "httponly" in cookie and "samesite=strict" in cookie


def test_s8_svg_logo_rejected(db, client):
    admin = make_user(db)
    svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
    res = client.post("/api/settings/upload-logo", headers=auth(admin),
                      files={"file": ("logo.svg", io.BytesIO(svg), "image/svg+xml")})
    assert res.status_code == 400
    res = client.post("/api/settings/upload-logo", headers=auth(admin),
                      files={"file": ("logo.png", io.BytesIO(b"no es png"), "image/png")})
    assert res.status_code == 400


def test_security_headers_present(client):
    res = client.get("/api/system/version")
    assert res.headers.get("x-content-type-options") == "nosniff"
    assert "default-src 'self'" in res.headers.get("content-security-policy", "")


# ---------------------------------------------------------------------------
# Empleados, permisos y versión
# ---------------------------------------------------------------------------
def test_employee_pin_collision_returns_409_instead_of_silent_change(db, client):
    admin = make_user(db)
    employee(db, pin="25")
    db.commit()
    with patch("app.services.two_way_sync.TwoWaySyncService._push_to_bioaccess_db", return_value={"ok": True}):
        res = client.post("/api/employees", headers=auth(admin),
                          json={"first_name": "Nuevo", "last_name": "Empleado", "biometric_pin": "25"})
    assert res.status_code == 409


def test_new_pin_skips_pins_with_historic_punches(db):
    from app.routers.employees import calculate_next_credentials
    db.add(AttendanceRaw(user_pin="1", timestamp=datetime(2026, 1, 5, 8, 0), punch_state=0))
    db.commit()
    with patch("psycopg2.connect", side_effect=RuntimeError("sin bioaccess")):
        assert calculate_next_credentials(db)["next_pin"] == "2"


def test_leaves_api_recalculates_attendance(db, client):
    admin = make_user(db)
    ofi = Shift(code="OFI", name="Oficina", entry_time=time(8), exit_time=time(17))
    db.add(ofi)
    db.flush()
    emp = employee(db)
    db.add(EmployeeShift(employee_id=emp.id, shift_id=ofi.id, effective_from=date(2026, 1, 1)))
    db.commit()
    Engine.process_day(db, emp, date(2026, 12, 2))
    assert record(db, emp, date(2026, 12, 2)).status == "absent"
    res = client.post("/api/leaves", headers=auth(admin), json={
        "employee_id": emp.id, "leave_type": "medico", "start_date": "2026-12-02", "end_date": "2026-12-02"})
    assert res.status_code == 200
    db.expire_all()
    assert record(db, emp, date(2026, 12, 2)).status == "leave"
    bad = client.post("/api/leaves", headers=auth(admin), json={
        "employee_id": emp.id, "leave_type": "medico", "start_date": "2026-12-05", "end_date": "2026-12-01"})
    assert bad.status_code == 422


def test_version_endpoint_and_dashboard(client, db):
    from app.version import __version__
    assert __version__ == "1.0.9"
    res = client.get("/api/system/version")
    assert res.status_code == 200 and res.json()["version"] == "1.0.9"
    html = client.get("/").text
    assert "v1.0.9" in html and 'id="app-version-badge"' in html
    admin = make_user(db)
    assert client.get("/api/system/stats", headers=auth(admin)).json()["app_version"] == "1.0.9"


# ---------------------------------------------------------------------------
# v1.0.1 — caso real CERVANTES QUIÑONEZ (30-nov-2026)
# ---------------------------------------------------------------------------
def _cervantes(db):
    kw = dict(has_break=True, break_duration_minutes=30, unmarked_break_penalty_minutes=30,
              expected_work_minutes=480, min_minutes_half_day=240)
    noc = Shift(code="TURNO_NOCTURNO", name="Jornada Nocturna Rotativa", entry_time=time(20), exit_time=time(8), is_overnight=True, **kw)
    d12 = Shift(code="TURNO_DIURNO_12H", name="Jornada Diurna Rotativa", entry_time=time(8), exit_time=time(20), **kw)
    pla = Shift(code="jornada_diurna_planta", name="Jornada Diurna Planta", entry_time=time(8), exit_time=time(18), **kw)
    db.add_all([noc, d12, pla])
    db.flush()
    emp = employee(db, pin="100", first="DAYANA GABRIELA", last="CERVANTES QUIÑONEZ")
    for s in (noc, pla, d12):
        db.add(EmployeeShift(employee_id=emp.id, shift_id=s.id, effective_from=date(2026, 1, 1), days_of_week="1,2,3,4,5,6,7"))
    for ts in ("2026-11-30T07:26:46", "2026-11-30T13:24:08", "2026-11-30T13:54:45", "2026-11-30T19:15:02"):
        punch(db, emp, datetime.fromisoformat(ts))
    db.commit()
    return emp, pla


def test_v101_four_punches_day_uses_full_day(db):
    emp, _ = _cervantes(db)
    r = Engine.process_day(db, emp, date(2026, 11, 30))
    assert r.shift.code == "TURNO_DIURNO_12H"
    assert r.first_check_in == datetime(2026, 11, 30, 7, 26, 46)
    assert r.last_check_out == datetime(2026, 11, 30, 19, 15, 2)
    assert r.break_minutes == 30 and r.regular_minutes == 480 and r.overtime_25_minutes == 198


def test_v101_report_refreshes_record_missing_a_later_punch(db):
    """Registro calculado por la versión anterior sin la marcación de las 19:15: el reporte lo detecta."""
    emp, pla = _cervantes(db)
    db.add(AttendanceProcessed(
        employee_id=emp.id, date=date(2026, 11, 30), shift_id=pla.id, status="early_departure",
        first_check_in=datetime(2026, 11, 30, 7, 26, 46), last_check_out=datetime(2026, 11, 30, 13, 54, 45),
        break_minutes=30, regular_minutes=357, total_worked_minutes=357, early_departure_minutes=245))
    db.commit()
    data = Reports.get_report_data(db, "diario", date(2026, 11, 30), date(2026, 11, 30))
    row = data["rows"][0]
    assert row[6] == "19:15:02"
    assert row[4] == "Jornada Diurna Rotativa"
    # Una vez corregido, el reporte no vuelve a recalcular
    assert Engine.sync_range_calculations_if_needed(db, date(2026, 11, 30), date(2026, 11, 30)) == 0


def test_v101_absent_record_with_punches_is_refreshed(db):
    emp, pla = _cervantes(db)
    db.add(AttendanceProcessed(employee_id=emp.id, date=date(2026, 11, 30), shift_id=pla.id, status="absent"))
    db.commit()
    assert Engine.sync_range_calculations_if_needed(db, date(2026, 11, 30), date(2026, 11, 30)) == 1
    assert record(db, emp, date(2026, 11, 30)).status != "absent"


def test_v101_today_unfinished_shift_is_in_progress(db):
    emp, _ = _cervantes(db)
    with patch("app.services.attendance_engine.get_ecuador_now", return_value=datetime(2026, 11, 30, 14, 0)):
        # A las 14:00 solo existen las marcaciones de la mañana
        db.query(AttendanceRaw).filter(AttendanceRaw.timestamp > datetime(2026, 11, 30, 14, 0)).delete()
        db.commit()
        r = Engine.process_day(db, emp, date(2026, 11, 30))
    assert r.status == "in_progress"
    assert r.early_departure_minutes == 0 and r.regular_minutes == 0


def test_v101_post_upgrade_recalculation_runs_once(db):
    from app.services import sync_scheduler
    from app.models.system_setting import SystemSetting
    calls = []
    with patch.object(sync_scheduler, "SessionLocal", return_value=db), \
            patch("app.services.attendance_engine.AttendanceCalculationEngine.calculate_range",
                  side_effect=lambda *a, **k: calls.append(1) or {"days_processed": 0, "errors": 0}):
        db.close = lambda: None
        sync_scheduler.post_upgrade_recalculation_job()
        sync_scheduler.post_upgrade_recalculation_job()
    assert len(calls) == 1
    assert db.query(SystemSetting).filter(SystemSetting.key.like("recalc_after_upgrade_%")).one().value == "done"


# ---------------------------------------------------------------------------
# v1.0.2 — la etiqueta Entrada/Salida del biométrico no decide el cálculo
# ---------------------------------------------------------------------------
def _planta_8_17(db):
    s = Shift(code="PLA", name="Planta", entry_time=time(8), exit_time=time(17), has_break=True,
              break_duration_minutes=30, unmarked_break_penalty_minutes=30, expected_work_minutes=480)
    db.add(s)
    db.flush()
    emp = employee(db, pin="50")
    db.add(EmployeeShift(employee_id=emp.id, shift_id=s.id, effective_from=date(2026, 1, 1)))
    return emp


@pytest.mark.parametrize("states", [(0, 0), (1, 1), (1, 0), (0, 1)])
def test_v102_device_labels_do_not_change_calculation(db, states):
    emp = _planta_8_17(db)
    punch(db, emp, datetime(2026, 11, 23, 8, 0), state=states[0])
    punch(db, emp, datetime(2026, 11, 23, 17, 0), state=states[1])
    db.commit()
    r = Engine.process_day(db, emp, date(2026, 11, 23))
    assert r.first_check_in == datetime(2026, 11, 23, 8, 0)
    assert r.last_check_out == datetime(2026, 11, 23, 17, 0)
    assert r.total_worked_minutes == 510 and r.status == "present"


def test_v102_raw_logs_show_interpreted_role(db, client):
    admin = make_user(db)
    emp = _planta_8_17(db)
    for h, m, st in ((8, 0, 0), (12, 30, 0), (12, 31, 0), (13, 0, 0), (17, 0, 0)):  # todas etiquetadas "Entrada"
        punch(db, emp, datetime(2026, 11, 23, h, m), state=st)
    db.commit()
    Engine.process_day(db, emp, date(2026, 11, 23))
    rows = client.get("/api/raw-logs?start_date=2026-11-23&end_date=2026-11-23", headers=auth(admin)).json()
    by_time = {r["timestamp"][11:16]: r for r in rows}
    assert by_time["08:00"]["interpreted_label"] == "Entrada"
    assert by_time["12:30"]["interpreted_label"] == "Salida almuerzo"
    assert by_time["12:31"]["interpreted_role"] == "duplicate"
    assert by_time["13:00"]["interpreted_label"] == "Regreso almuerzo"
    assert by_time["17:00"]["interpreted_label"] == "Salida"
    assert by_time["17:00"]["device_state_label"] == "Entrada"

    data = Reports.get_report_data(db, "marcaciones_detalladas", date(2026, 11, 23), date(2026, 11, 23))
    idx = data["headers"].index("Uso en el Cálculo")
    assert [r[idx] for r in data["rows"]][-1] == "Salida"


# ---------------------------------------------------------------------------
# v1.0.3 — regla de horas extra de sábado, domingo y feriado
#   Casilla activada:    todas las horas del día al 100%.
#   Casilla desactivada: 8 h normales y solo el excedente al 100%.
#   Lunes a viernes:     igual con o sin casilla (excedente a Ext 50%).
# ---------------------------------------------------------------------------
def _office(db, gen100):
    s = Shift(code="OFI", name="Oficina", entry_time=time(8, 30), exit_time=time(17, 30), has_break=True,
              break_duration_minutes=30, unmarked_break_penalty_minutes=30, expected_work_minutes=480)
    db.add(s)
    db.flush()
    emp = employee(db, pin="77", gen100=gen100)
    db.add(EmployeeShift(employee_id=emp.id, shift_id=s.id, effective_from=date(2026, 1, 1), days_of_week="1,2,3,4,5"))
    return emp


@pytest.mark.parametrize("gen100,day,holiday,expected", [
    (True,  date(2026, 11, 28), False, (0, 0, 600)),    # sábado, casilla SÍ: 10 h al 100%
    (False, date(2026, 11, 28), False, (480, 120, 0)),  # sábado, casilla NO: 8 normales + 2 en Ext 50% (v1.0.5)
    (True,  date(2026, 11, 29), False, (0, 0, 600)),    # domingo, SÍ
    (False, date(2026, 11, 29), False, (480, 120, 0)),  # domingo, NO
    (True,  date(2026, 11, 23), True,  (0, 0, 600)),    # feriado, SÍ
    (False, date(2026, 11, 23), True,  (480, 120, 0)),  # feriado, NO
    (True,  date(2026, 11, 23), False, (480, 120, 0)),  # lunes, SÍ: normal + Ext 50%
    (False, date(2026, 11, 23), False, (480, 120, 0)),  # lunes, NO: igual
])
def test_v103_weekend_holiday_overtime_rule(db, gen100, day, holiday, expected):
    emp = _office(db, gen100)
    if holiday:
        db.add(Holiday(name="Feriado", date=day))
    punch(db, emp, datetime.combine(day, time(8, 0)))
    punch(db, emp, datetime.combine(day, time(18, 30)))   # 10,5 h - 30 min almuerzo = 10 h
    db.commit()
    r = Engine.process_day(db, emp, day)
    ot50 = r.overtime_25_minutes + r.overtime_50_minutes
    assert (r.regular_minutes, ot50, r.overtime_100_minutes) == expected
    if gen100 and (holiday or day.isoweekday() in (6, 7)):
        assert r.late_minutes == 0 and r.early_departure_minutes == 0


def test_v103_saturday_night_shift_counts_by_entry_day(db):
    noc = Shift(code="NOC", name="Nocturna", entry_time=time(20), exit_time=time(8), is_overnight=True,
                has_break=True, break_duration_minutes=30, unmarked_break_penalty_minutes=30, expected_work_minutes=480)
    db.add(noc)
    db.flush()
    emp = employee(db, pin="78", gen100=True)
    db.add(EmployeeShift(employee_id=emp.id, shift_id=noc.id, effective_from=date(2026, 1, 1), days_of_week="1,2,3,4,5,6,7"))
    for a, b in (("2026-11-27T20:00", "2026-11-28T08:00"), ("2026-11-28T20:00", "2026-11-29T08:00")):
        punch(db, emp, datetime.fromisoformat(a))
        punch(db, emp, datetime.fromisoformat(b))
    db.commit()
    fri = Engine.process_day(db, emp, date(2026, 11, 27))   # entra viernes: día normal
    sat = Engine.process_day(db, emp, date(2026, 11, 28))   # entra sábado: todo al 100%
    assert fri.regular_minutes == 480 and fri.overtime_25_minutes == 210 and fri.overtime_100_minutes == 0
    assert sat.regular_minutes == 0 and sat.overtime_100_minutes == 690


def test_v103_weekday_day_off_worked_is_normal_day(db):
    d12 = Shift(code="D12", name="Diurna", entry_time=time(8), exit_time=time(20), has_break=True,
                break_duration_minutes=30, unmarked_break_penalty_minutes=30, expected_work_minutes=480)
    db.add(d12)
    db.flush()
    emp = employee(db, pin="79", gen100=True)
    db.add(EmployeeShift(employee_id=emp.id, shift_id=d12.id, effective_from=date(2026, 1, 1), days_of_week="1,3,4,5"))
    punch(db, emp, datetime(2026, 11, 24, 8, 0))   # martes = día libre
    punch(db, emp, datetime(2026, 11, 24, 18, 30))
    db.commit()
    r = Engine.process_day(db, emp, date(2026, 11, 24))
    assert r.day_type == "regular" and r.origin_reference == "Día libre trabajado"
    assert r.regular_minutes == 480 and r.overtime_25_minutes == 120 and r.overtime_100_minutes == 0


# ---------------------------------------------------------------------------
# v1.0.4 — columna Feriado 100% para sábado/domingo/feriado y fecha+hora en reportes
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("day,holiday", [(date(2026, 11, 28), False), (date(2026, 11, 29), False), (date(2026, 11, 23), True)])
def test_v104_weekend_and_holiday_100_go_to_feriado_column(db, day, holiday):
    emp = _office(db, gen100=True)
    if holiday:
        db.add(Holiday(name="Feriado", date=day))
    punch(db, emp, datetime.combine(day, time(8, 0)))
    punch(db, emp, datetime.combine(day, time(17, 30)))
    db.commit()
    Engine.process_day(db, emp, day)
    data = Reports.get_report_data(db, "diario", day, day)
    h = data["headers"]
    row = data["rows"][0]
    assert row[h.index("Feriado 100%")] == "9.0 hrs"
    assert row[h.index("Ext 100%")] == "-"
    assert row[h.index("Entrada")] == "08:00:00"
    assert row[h.index("Salida")] == "17:30:00"


def test_v104_night_shift_report_shows_times(db):
    noc = Shift(code="NOC", name="Nocturna", entry_time=time(20), exit_time=time(8), is_overnight=True,
                has_break=True, break_duration_minutes=30, unmarked_break_penalty_minutes=30, expected_work_minutes=480)
    db.add(noc)
    db.flush()
    emp = employee(db, pin="81")
    db.add(EmployeeShift(employee_id=emp.id, shift_id=noc.id, effective_from=date(2026, 1, 1), days_of_week="1,2,3,4,5,6,7"))
    punch(db, emp, datetime(2026, 11, 23, 19, 55))
    punch(db, emp, datetime(2026, 11, 24, 8, 5))
    db.commit()
    Engine.process_day(db, emp, date(2026, 11, 23))
    row = Reports.get_report_data(db, "diario", date(2026, 11, 23), date(2026, 11, 23))["rows"][0]
    assert "19:55:00" in row and "08:05:00" in row   # v1.0.5: solo la hora


# ---------------------------------------------------------------------------
# v1.0.5 — el reporte recalcula todo al generarse
# ---------------------------------------------------------------------------
def _row(db, emp, day):
    data = Reports.get_report_data(db, "diario", day, day, employee_id=emp.id)
    h = data["headers"]
    r = data["rows"][0]
    return {k: r[h.index(k)] for k in ("Horas Normal", "Ext 50%", "Ext 100%", "Feriado 100%", "Entrada", "Salida", "Estado")}


def test_v105_romero_flag_change_is_reflected_when_report_is_generated(db, client):
    """Caso ROMERO CEDEÑO: se quita la casilla 100% y el reporte debe salir con la regla nueva."""
    admin = make_user(db)
    emp = _office(db, gen100=True)
    sat = date(2026, 11, 28)
    punch(db, emp, datetime.combine(sat, time(8, 0)))
    punch(db, emp, datetime.combine(sat, time(18, 30)))
    db.commit()
    assert _row(db, emp, sat)["Feriado 100%"] == "10.0 hrs"

    # 1) Cambio desde la pantalla del perfil (API): recalcula de inmediato
    with patch("app.services.two_way_sync.TwoWaySyncService._push_to_bioaccess_db", return_value={"ok": True}):
        res = client.put(f"/api/employees/{emp.id}", headers=auth(admin), json={"generates_holiday_overtime": False})
    assert res.status_code == 200
    db.expire_all()
    assert record(db, emp, sat).overtime_50_minutes == 120
    row = _row(db, emp, sat)
    assert (row["Horas Normal"], row["Ext 50%"], row["Feriado 100%"]) == ("8.0 hrs", "2.0 hrs", "-")

    # 2) Cambio por cualquier otra vía (sin pasar por la API): el reporte igual lo recalcula al generarse
    emp.generates_holiday_overtime = True
    db.commit()
    row = _row(db, emp, sat)
    assert (row["Horas Normal"], row["Ext 50%"], row["Feriado 100%"]) == ("0.0 hrs", "-", "10.0 hrs")


def test_v105_completed_incomplete_day_follows_current_rules(db, client):
    """Jornada incompleta completada a mano: conserva la hora corregida y se recalcula con la regla vigente."""
    admin = make_user(db)
    emp = _office(db, gen100=True)
    sun = date(2026, 11, 29)
    punch(db, emp, datetime.combine(sun, time(8, 0)))
    db.commit()
    Engine.process_day(db, emp, sun)
    rec = record(db, emp, sun)
    assert rec.status == "missing_punch"

    res = client.post("/api/attendance/correct", headers=auth(admin), json={
        "attendance_processed_id": rec.id, "field_changed": "last_check_out",
        "new_value": "2026-11-29 18:30", "reason": "Olvidó marcar salida"})
    assert res.status_code == 200
    row = _row(db, emp, sun)
    assert (row["Salida"], row["Feriado 100%"]) == ("18:30:00", "10.0 hrs")

    emp.generates_holiday_overtime = False
    db.commit()
    row = _row(db, emp, sun)
    assert (row["Entrada"], row["Salida"]) == ("08:00:00", "18:30:00")      # la corrección se conserva
    assert (row["Horas Normal"], row["Ext 50%"], row["Feriado 100%"]) == ("8.0 hrs", "2.0 hrs", "-")
    assert record(db, emp, sun).is_manually_corrected is True


def test_v105_new_punch_after_report_is_included_next_time(db):
    emp = _office(db, gen100=False)
    mon = date(2026, 11, 23)
    punch(db, emp, datetime.combine(mon, time(8, 30)))
    db.commit()
    assert _row(db, emp, mon)["Estado"] == "MISSING_PUNCH"
    punch(db, emp, datetime.combine(mon, time(17, 30)))     # llega la salida (sync o archivo USB)
    db.commit()
    row = _row(db, emp, mon)
    assert (row["Salida"], row["Estado"]) == ("17:30:00", "PRESENT")


def test_v105_manual_minute_adjustment_is_kept(db, client):
    admin = make_user(db)
    emp = _office(db, gen100=False)
    mon = date(2026, 11, 23)
    punch(db, emp, datetime.combine(mon, time(8, 30)))
    punch(db, emp, datetime.combine(mon, time(19, 30)))
    db.commit()
    Engine.process_day(db, emp, mon)
    rec = record(db, emp, mon)
    res = client.post("/api/attendance/correct", headers=auth(admin), json={
        "attendance_processed_id": rec.id, "field_changed": "overtime_25_minutes", "new_value": "60",
        "reason": "Solo 1 h extra autorizada"})
    assert res.status_code == 200
    assert _row(db, emp, mon)["Ext 50%"] == "1.0 hrs"


def test_v105_closed_period_not_recalculated_by_report(db):
    emp = _office(db, gen100=True)
    sat = date(2026, 11, 28)
    punch(db, emp, datetime.combine(sat, time(8, 0)))
    punch(db, emp, datetime.combine(sat, time(18, 30)))
    db.commit()
    Engine.process_day(db, emp, sat)
    db.add(PayrollPeriod(name="Nov", start_date=date(2026, 11, 1), end_date=date(2026, 11, 30)))
    emp.generates_holiday_overtime = False
    db.commit()
    assert _row(db, emp, sat)["Feriado 100%"] == "10.0 hrs"   # mes cerrado: se mantiene lo pagado


# ---------------------------------------------------------------------------
# v1.0.6 — baja segura en el biométrico y revisión de PIN reutilizados
# ---------------------------------------------------------------------------
class FakeBio:
    """BioAccess simulado: guarda el SQL ejecutado y una tabla pers_biotemplate en memoria."""
    def __init__(self, templates=None):
        self.executed = []
        self.templates = list(templates or [])   # dicts
        self.redis = []

    def conn(self):
        bio = self

        class Cur:
            description = None
            rowcount = 1
            def __init__(self):
                self._rows, self._one = [], None
            def execute(self, sql, params=None):
                bio.executed.append((sql, params))
                self._rows, self._one, self.description = [], None, None
                if sql.startswith("SELECT * FROM pers_biotemplate"):
                    rows = [t for t in bio.templates if t["person_pin"] == params[0]]
                    cols = ["id", "person_pin", "bio_type", "template_no", "template_no_index", "template",
                            "major_ver", "minor_ver", "valid_type", "duress", "create_time"]
                    self.description = [(c,) for c in cols]
                    self._rows = [tuple(t.get(c) for c in cols) for t in rows]
                elif sql.startswith("DELETE FROM pers_biotemplate"):
                    bio.templates = [t for t in bio.templates if t["person_pin"] != params[0]]
                elif sql.startswith("INSERT INTO pers_biotemplate"):
                    cols = sql.split("(", 1)[1].split(")", 1)[0].split(", ")
                    bio.templates.append(dict(zip(cols, params)))
                elif "COALESCE(MAX(id), 0) + 1 FROM adms_cmd_id" in sql:
                    self._one = (len([1 for s, _ in bio.executed if "INSERT INTO adms_cmd_id" in s]) + 1,)
            def fetchall(self):
                return self._rows
            def fetchone(self):
                return self._one
            def close(self):
                pass

        class Conn:
            def cursor(self):
                return Cur()
            def commit(self):
                pass
            def rollback(self):
                pass
            def close(self):
                pass
        return Conn()

    def redis_client(self):
        bio = self

        class R:
            def get(self, k):
                return None
            def set(self, k, v):
                pass
            def rpush(self, k, v):
                bio.redis.append(v)
        return R()

    def commands(self):
        return [p[3] for s, p in self.executed if "INSERT INTO adms_devcmd" in s]

    def patches(self):
        return (patch("app.services.two_way_sync.get_bioaccess_db_conn", side_effect=lambda *a, **k: self.conn()),
                patch("app.services.two_way_sync.get_bioaccess_redis_client", side_effect=lambda: self.redis_client()))


def test_v106_deactivate_keeps_user_on_device_without_biometrics(db, client):
    admin = make_user(db)
    emp = employee(db, pin="72", first="RONDALD", last="OJEDA")
    db.commit()
    bio = FakeBio([{"id": "t1", "person_pin": "72", "bio_type": 1, "template_no": 6, "template_no_index": 0,
                    "template": "QUJD\nREVG", "major_ver": 12, "minor_ver": 0, "valid_type": 1, "duress": 0,
                    "create_time": datetime(2026, 10, 1, 8, 0)},
                   {"id": "t2", "person_pin": "72", "bio_type": 9, "template_no": 0, "template_no_index": 0,
                    "template": "RkFDRQ==", "major_ver": 39, "minor_ver": 1, "valid_type": 1, "duress": 0,
                    "create_time": None}])
    p1, p2 = bio.patches()
    with p1, p2:
        assert client.delete(f"/api/employees/{emp.id}", headers=auth(admin)).status_code == 200
    db.expire_all()
    cmds = bio.commands()
    # Se borra el usuario (con todas sus huellas y rostros) y se vuelve a crear vacío con el mismo PIN
    assert "DATA DELETE biodata Pin=72\r\n" in cmds
    i_del = cmds.index("DATA DELETE user Pin=72\r\n")
    assert cmds[-1].startswith("DATA UPDATE user") and i_del == len(cmds) - 2
    assert "Pin=72\t" in cmds[-1] and "Name=BAJA - RONDALD OJEDA" in cmds[-1] and "Privilege=0" in cmds[-1]
    assert bio.templates == []                                      # BioAccess no puede devolverle la huella
    upd = [p for s, p in bio.executed if s.startswith("UPDATE pers_person SET name")][0]
    assert upd == ("BAJA - RONDALD", "72")                          # sigue activo en BioAccess: PIN ocupado
    e = db.get(Employee, emp.id)
    assert e.is_active is False and e.deactivated_at is not None and e.device_blocked is True
    assert e.has_fingerprint is False and e.has_face is False
    from app.models.biometric_backup import BiometricTemplateBackup
    assert db.query(BiometricTemplateBackup).filter_by(employee_id=emp.id).count() == 2

    # Reactivar: se devuelven las plantillas y el nombre
    bio2 = FakeBio()
    p1, p2 = bio2.patches()
    with p1, p2:
        assert client.post(f"/api/employees/{emp.id}/activate", headers=auth(admin)).status_code == 200
    db.expire_all()
    cmds = bio2.commands()
    assert sum(1 for c in cmds if c.startswith("DATA UPDATE biodata Pin=72")) == 2
    fp = [c for c in cmds if "Type=1" in c and c.startswith("DATA UPDATE biodata")][0]
    assert "No=6" in fp and "MajorVer=12" in fp and "Tmp=QUJDREVG\r\n" in fp
    assert any("Name=RONDALD OJEDA" in c for c in cmds)
    assert {t["person_pin"] for t in bio2.templates} == {"72"} and len(bio2.templates) == 2
    e = db.get(Employee, emp.id)
    assert e.is_active is True and e.deactivated_at is None and e.device_blocked is False
    assert db.query(BiometricTemplateBackup).filter_by(employee_id=emp.id).count() == 0


def test_v106_bioaccess_sync_does_not_reactivate_or_rename_a_system_baja(db):
    from app.services.biometric_import_service import BiometricImportService
    emp = employee(db, pin="72", first="RONDALD", last="OJEDA")
    emp.is_active = False
    emp.deactivated_at = datetime(2026, 11, 25, 14, 28)
    emp.updated_at = datetime(2026, 11, 25, 19, 28)
    db.commit()

    class Cur:
        def execute(self, sql, params=None):
            if "FROM pers_person" in sql:   # el equipo le dio el PIN 72 a otra persona y BioAccess lo activó
                self.rows = [(1, "72", "CARLOS", "CASTRO", None, None, None, None, None, None, 0, datetime(2026, 12, 8, 11, 0))]
            elif "att_transaction" in sql:
                self.rows = [("72", datetime(2026, 12, 8, 11, 7, 6), 0, 1)]
            else:
                self.rows = []
        def fetchall(self):
            return self.rows
        def close(self):
            pass

    class Conn:
        def cursor(self):
            return Cur()
        def rollback(self):
            pass
        def close(self):
            pass

    with patch("app.services.biometric_import_service.psycopg2.connect", return_value=Conn()):
        BiometricImportService.sync_from_biometric(db)
    db.expire_all()
    e = db.get(Employee, emp.id)
    assert e.is_active is False and e.first_name == "RONDALD"


def test_v106_reused_pin_punches_are_retained_and_can_be_reassigned(db, client):
    admin = make_user(db)
    s = Shift(code="OFI", name="Oficina", entry_time=time(8, 0), exit_time=time(17, 0), expected_work_minutes=480)
    db.add(s)
    db.flush()
    old = employee(db, pin="8", first="CARLOS", last="CASTRO")
    new = employee(db, pin="134", first="ERIKA", last="DELGADO")
    for e in (old, new):
        db.add(EmployeeShift(employee_id=e.id, shift_id=s.id, effective_from=date(2026, 1, 1), days_of_week="1,2,3,4,5"))
    old.is_active = False
    old.deactivated_at = datetime(2026, 12, 1, 14, 0)
    punch(db, old, datetime(2026, 11, 30, 8, 0))          # antes de la baja: es de Carlos
    punch(db, old, datetime(2026, 12, 2, 8, 0))           # después: otra persona con el PIN 8
    punch(db, old, datetime(2026, 12, 2, 17, 0))
    db.commit()

    review = client.get("/api/employees/baja-review", headers=auth(admin)).json()
    assert [r["id"] for r in review["retained"]] == [old.id]
    assert review["retained"][0]["punches"]["count"] == 2
    assert review["total_alerts"] == 1
    assert client.get("/api/system/stats", headers=auth(admin)).json()["baja_alerts"] == 1

    res = client.post(f"/api/employees/baja-review/{old.id}/reassign", headers=auth(admin),
                      json={"target_employee_id": new.id})
    assert res.status_code == 200 and res.json()["moved"] == 2
    row = _row(db, new, date(2026, 12, 2))
    assert (row["Entrada"], row["Salida"], row["Estado"]) == ("08:00:00", "17:00:00", "PRESENT")
    # la marcación anterior a la baja sigue siendo de Carlos y ya no hay alertas
    assert db.query(AttendanceRaw).filter_by(employee_id=old.id).count() == 1
    assert client.get("/api/employees/baja-review", headers=auth(admin)).json()["total_alerts"] == 0


def test_v106_employee_reactivated_by_device_is_detected_and_deactivated_again(db, client):
    from app.models.audit import AuditLog
    admin = make_user(db)
    emp = employee(db, pin="72", first="RONDALD", last="OJEDA")   # activo otra vez por la sincronización
    db.add(AuditLog(user_id=admin.id, action="DEACTIVATE", entity="employee", entity_id=str(emp.id),
                    details="Empleado desactivado", created_at=datetime(2026, 11, 25, 19, 28, 2)))
    punch(db, emp, datetime(2026, 12, 8, 11, 7, 6))
    db.commit()

    review = client.get("/api/employees/baja-review", headers=auth(admin)).json()
    r = review["reactivated"][0]
    assert r["id"] == emp.id and r["deactivated_on"].startswith("2026-11-25T14:28") and r["punches"]["count"] == 1

    bio = FakeBio()
    p1, p2 = bio.patches()
    with p1, p2:
        res = client.post(f"/api/employees/baja-review/{emp.id}/deactivate", headers=auth(admin),
                          json={"apply_on_device": False})
    assert res.status_code == 200
    assert bio.commands() == []                                       # solo en el sistema
    db.expire_all()
    e = db.get(Employee, emp.id)
    assert e.is_active is False and e.deactivated_at == datetime(2026, 11, 25, 14, 28, 2)
    review = client.get("/api/employees/baja-review", headers=auth(admin)).json()
    assert review["reactivated"] == [] and review["retained"][0]["id"] == emp.id


def test_v106_punch_belongs_to_linked_employee_not_to_pin(db):
    a = employee(db, pin="8", first="A", last="Uno")
    b = employee(db, pin="9", first="B", last="Dos")
    db.add(AttendanceRaw(user_pin="8", employee_id=b.id, timestamp=datetime(2026, 12, 2, 8, 0), punch_state=0))
    db.add(AttendanceRaw(user_pin="8", employee_id=None, timestamp=datetime(2026, 12, 2, 9, 0), punch_state=0))
    db.commit()
    start, end = datetime(2026, 12, 2), datetime(2026, 12, 3)
    assert [p.timestamp.hour for p in Engine._punches_between(db, a, start, end)] == [9]
    assert [p.timestamp.hour for p in Engine._punches_between(db, b, start, end)] == [8]


def test_v106_excel_import_does_not_reactivate_a_baja(db):
    from app.services.file_importer import FileImporterService
    emp = employee(db, pin="72", first="RONDALD", last="OJEDA")
    emp.is_active = False
    emp.deactivated_at = datetime(2026, 11, 25, 14, 28)
    db.commit()
    csv = f"codigo,pin,nombres,apellidos\n{emp.employee_code},72,RONDALD JOSE,OJEDA\n".encode()
    res = FileImporterService.import_employees_file(db, csv, "e.csv")
    db.expire_all()
    assert db.get(Employee, emp.id).is_active is False
    assert any("dado de baja" in x for x in res.errors)


def test_v107_transfer_pin_to_new_person_and_to_existing_employee(db, client):
    """Caso real: el equipo dio el PIN 8 a Erika y el 72 a Carlos Castro; se deja así."""
    from app.models.audit import AuditLog
    admin = make_user(db)
    s = Shift(code="OFI", name="Oficina", entry_time=time(7, 30), exit_time=time(19, 0), expected_work_minutes=480)
    db.add(s)
    db.flush()
    carlos8 = employee(db, pin="8", first="CARLOS", last="CASTRO")
    carlos46 = employee(db, pin="46", first="CARLOS", last="CASTRO")
    rondald = employee(db, pin="72", first="RONDALD", last="OJEDA")
    db.add(EmployeeShift(employee_id=carlos8.id, shift_id=s.id, effective_from=date(2026, 1, 1), days_of_week="1,2,3,4,5,6"))
    for e, when in ((carlos8, datetime(2026, 11, 25, 19, 26)), (carlos8, datetime(2026, 12, 1, 19, 0)),
                    (rondald, datetime(2026, 11, 25, 19, 28)), (carlos46, datetime(2026, 11, 27, 14, 16))):
        db.add(AuditLog(user_id=admin.id, action="DEACTIVATE", entity="employee", entity_id=str(e.id),
                        details="baja", created_at=when))
    punch(db, carlos8, datetime(2026, 11, 24, 7, 25))     # Carlos antes de la baja
    punch(db, carlos8, datetime(2026, 12, 2, 7, 30))      # Erika con el PIN 8
    punch(db, carlos8, datetime(2026, 12, 2, 19, 0))
    punch(db, rondald, datetime(2026, 12, 8, 11, 7))      # Carlos con el PIN 72
    punch(db, carlos46, datetime(2026, 11, 30, 9, 11))    # historial de Carlos con el 46
    db.commit()

    review = client.get("/api/employees/baja-review", headers=auth(admin)).json()
    sug = {r["biometric_pin"]: r["suggested_since"] for r in review["reactivated"]}
    assert sug["8"].startswith("2026-11-25T14:26")         # la primera baja, cuando el equipo liberó el PIN

    bio = FakeBio()
    p1, p2 = bio.patches()
    with p1, p2:
        res = client.post(f"/api/employees/baja-review/{carlos8.id}/transfer-pin", headers=auth(admin), json={
            "since": sug["8"], "new_person": {"first_name": "ERIKA", "last_name": "DELGADO"}})
        assert res.status_code == 200, res.text
        erika_id = res.json()["employee_id"]
        assert res.json()["moved"] == 2 and res.json()["archived_as"] == f"8-B{carlos8.id}"

        res = client.post(f"/api/employees/baja-review/{rondald.id}/transfer-pin", headers=auth(admin), json={
            "since": sug["72"], "existing_employee_id": carlos46.id})
        assert res.status_code == 200, res.text
        assert res.json()["moved"] == 1 and res.json()["previous_pin"] == "46"
    db.expire_all()

    erika = db.get(Employee, erika_id)
    assert erika.biometric_pin == "8" and erika.is_active and len([a for a in erika.shifts if a.is_active]) == 1
    assert db.get(Employee, carlos46.id).biometric_pin == "72"
    old8 = db.get(Employee, carlos8.id)
    assert old8.biometric_pin == f"8-B{carlos8.id}" and not old8.is_active
    assert db.query(AttendanceRaw).filter_by(employee_id=carlos8.id).count() == 1   # su historial
    reserved = db.query(Employee).filter_by(biometric_pin="46").one()
    assert not reserved.is_active and reserved.deactivated_at is not None

    cmds = bio.commands()
    assert any("Pin=8\t" in c and "Name=ERIKA DELGADO" in c for c in cmds)
    assert any("Pin=72\t" in c and "Name=CARLOS CASTRO" in c for c in cmds)
    assert not any("B" in c.split("Pin=")[1][:6] for c in cmds if "Pin=" in c)    # nada para fichas archivadas

    row = _row(db, erika, date(2026, 12, 2))
    assert (row["Entrada"], row["Salida"]) == ("07:30:00", "19:00:00")
    review = client.get("/api/employees/baja-review", headers=auth(admin)).json()
    assert review["total_alerts"] == 0
    assert f"8-B{carlos8.id}" not in [r["biometric_pin"] for r in review["pending_block"]]

    # La sincronización con BioAccess no crea un empleado nuevo con el PIN 46 ni reactiva nada
    from app.services.biometric_import_service import BiometricImportService

    class Cur:
        def execute(self, sql, params=None):
            self.rows = []
            if "FROM pers_person" in sql:
                self.rows = [(1, "8", "ERIKA", "DELGADO", None, None, None, None, None, None, 0, datetime(2026, 12, 8, 12)),
                             (2, "72", "CARLOS", "CASTRO", None, None, None, None, None, None, 0, datetime(2026, 12, 8, 12)),
                             (3, "46", "CARLOS", "CASTRO", None, None, None, None, None, None, 0, datetime(2026, 12, 8, 12))]
        def fetchall(self):
            return self.rows
        def close(self):
            pass

    class Conn:
        def cursor(self):
            return Cur()
        def rollback(self):
            pass
        def close(self):
            pass

    with patch("app.services.biometric_import_service.psycopg2.connect", return_value=Conn()):
        BiometricImportService.sync_from_biometric(db)
    assert db.query(Employee).filter_by(biometric_pin="46").count() == 1
    assert db.query(Employee).filter_by(biometric_pin="46").one().is_active is False



def test_v109_device_command_results_report_status(db, client):
    admin = make_user(db)

    class Cur:
        def execute(self, sql, params=None):
            self.params = params
        def fetchall(self):
            return [(10, "SN1", "DATA DELETE user Pin=46\r\n", datetime(2026, 12, 8, 12), datetime(2026, 12, 8, 12, 0, 5), "0"),
                    (9, "SN1", "DATA DELETE biodata Pin=46\r\n", datetime(2026, 12, 8, 12), datetime(2026, 12, 8, 12, 0, 5), "-1002"),
                    (8, "SN1", "DATA UPDATE user Pin=46\tName=BAJA\r\n", datetime(2026, 12, 8, 12), None, None)]
        def close(self):
            pass

    class Conn:
        def cursor(self):
            return Cur()
        def close(self):
            pass

    with patch("app.services.two_way_sync.get_bioaccess_db_conn", return_value=Conn()):
        res = client.get("/api/devices/bioaccess-commands?pin=46", headers=auth(admin))
    assert res.status_code == 200
    assert [i["status"] for i in res.json()["items"]] == ["correcto", "rechazado", "pendiente"]
