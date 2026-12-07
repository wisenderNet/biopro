import pytest
from datetime import datetime, date, time, timedelta
from unittest.mock import patch, MagicMock
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models
from app.main import app
from app.database import Base, get_db
from app.models.user import User
from app.models.department import Department
from app.models.employee import Employee
from app.models.shift import Shift
from app.models.attendance_record import AttendanceProcessed
from app.services.auth_service import AuthService
from app.services.biometric_import_service import BiometricImportService


@pytest.fixture
def client_and_db():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool
    )
    Base.metadata.create_all(bind=engine)
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    db = TestingSessionLocal()
    admin = User(
        username="admin_dept_test",
        hashed_password=AuthService.get_password_hash("testpass123"),
        full_name="Admin Dept Test",
        role="admin",
        allowed_modules="all",
        is_active=True
    )
    dept_old = Department(code="15", name="SIMPLE")
    dept_new = Department(code="12", name="PRODUCCION")
    db.add_all([admin, dept_old, dept_new])
    db.commit()
    db.refresh(dept_old)
    db.refresh(dept_new)

    shift = Shift(
        code="DIURNO",
        name="Diurno",
        shift_type="fixed",
        entry_time=time(8, 0),
        exit_time=time(17, 0),
        expected_work_minutes=480,
        is_active=True
    )
    db.add(shift)
    db.commit()
    db.refresh(shift)

    emp = Employee(
        employee_code="EMP-0007",
        biometric_pin="7",
        first_name="VALLEJO MURILLO",
        last_name="CARLOS ALEXANDER",
        department_id=dept_old.id,
        is_active=True
    )
    db.add(emp)
    db.commit()
    db.refresh(emp)

    rec = AttendanceProcessed(
        employee_id=emp.id,
        date=date(2026, 11, 20),
        shift_id=shift.id,
        first_check_in=datetime(2026, 11, 20, 8, 0, 0),
        last_check_out=datetime(2026, 11, 20, 17, 0, 0),
        regular_minutes=480,
        total_worked_minutes=480,
        status="present"
    )
    db.add(rec)
    db.commit()

    def override_get_db():
        session = TestingSessionLocal()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)
    token = AuthService.create_access_token({"sub": admin.username, "role": admin.role, "user_id": admin.id})
    headers = {"Authorization": f"Bearer {token}"}

    yield client, db, headers, emp.id, dept_old.id, dept_new.id

    app.dependency_overrides.clear()
    db.close()


def test_update_employee_department_pushes_to_bioaccess_and_appears_in_dept_report(client_and_db):
    client, db, headers, emp_id, dept_old_id, dept_new_id = client_and_db

    with patch("app.services.two_way_sync.TwoWaySyncService._push_to_bioaccess_db") as mock_push:
        res = client.put(
            f"/api/employees/{emp_id}",
            json={"department_id": dept_new_id},
            headers=headers
        )
        assert res.status_code == 200
        body = res.json()
        assert body["department_id"] == dept_new_id
        assert body["department"]["name"] == "PRODUCCION"

        mock_push.assert_called_once()
        _, kwargs = mock_push.call_args
        assert kwargs["dept_code"] == "12"
        assert kwargs["dept_name"] == "PRODUCCION"

    # Reporte filtrado por el nuevo departamento debe incluir al empleado
    res_new = client.get(
        f"/api/reports/preview?type=diario&start_date=2026-11-20&end_date=2026-11-20&department_id={dept_new_id}",
        headers=headers
    )
    assert res_new.status_code == 200
    assert res_new.json()["total_records"] == 1
    assert "VALLEJO MURILLO" in res_new.json()["rows"][0][2]

    # Reporte del departamento anterior ya no debe incluirlo
    res_old = client.get(
        f"/api/reports/preview?type=diario&start_date=2026-11-20&end_date=2026-11-20&department_id={dept_old_id}",
        headers=headers
    )
    assert res_old.status_code == 200
    assert res_old.json()["total_records"] == 0


def test_sync_from_biometric_does_not_overwrite_newer_local_department(client_and_db):
    client, db, headers, emp_id, dept_old_id, dept_new_id = client_and_db

    emp = db.query(Employee).filter(Employee.id == emp_id).first()
    emp.department_id = dept_new_id
    emp.updated_at = datetime.utcnow()
    db.commit()

    # Simular que BioAccess aún tiene update_time viejo (-5h respecto a hace 1 hora)
    stale_bio_update_local = datetime.utcnow() - timedelta(hours=6)

    mock_cur = MagicMock()
    mock_cur.fetchall.side_effect = [
        [("bio-old", "15", "SIMPLE"), ("bio-new", "12", "PRODUCCION")],  # auth_department
        [],  # pers_biotemplate
        [("p-1", "7", "VALLEJO MURILLO", "CARLOS ALEXANDER", "bio-old", None, None, None, None, None, 0, stale_bio_update_local)],  # pers_person
        [],  # att_transaction
        [],  # acc_transaction
    ]
    mock_conn = MagicMock()
    mock_conn.cursor.return_value = mock_cur

    with patch("app.services.biometric_import_service.psycopg2.connect", return_value=mock_conn), \
         patch("app.services.attendance_engine.AttendanceCalculationEngine.calculate_range"):
        BiometricImportService.sync_from_biometric(db)

    db.refresh(emp)
    assert emp.department_id == dept_new_id
