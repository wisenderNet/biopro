import pytest
from datetime import datetime
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.main import app
from app.config import settings
from app.database import Base, get_db
from app.models.user import User
from app.models.employee import Employee
from app.models.device import Device
from app.models.attendance_raw import AttendanceRaw
from app.services.auth_service import AuthService
from app.services.zkteco_adms import ZKTecoADMSService

@pytest.fixture
def client_and_db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    
    db = TestingSessionLocal()
    # Crear usuario admin
    admin = User(
        username="admin_test",
        hashed_password=AuthService.get_password_hash("testpass123"),
        full_name="Admin Test",
        role="admin",
        is_active=True
    )
    db.add(admin)
    db.commit()

    def override_get_db():
        try:
            yield db
        finally:
            pass

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)
    
    yield client, db, admin
    
    app.dependency_overrides.clear()
    db.close()

def test_settings_bioaccess_configuration():
    """Verifica que las configuraciones de BioAccess y Redis estén externalizadas correctamente."""
    assert hasattr(settings, "BIOACCESS_DB_HOST")
    assert hasattr(settings, "BIOACCESS_DB_PORT")
    assert hasattr(settings, "BIOACCESS_REDIS_HOST")
    assert hasattr(settings, "BIOACCESS_REDIS_PORT")
    assert hasattr(settings, "DEFAULT_DEVICE_SN")
    assert settings.BIOACCESS_DB_PORT == 5442
    assert settings.BIOACCESS_REDIS_PORT == 6390
    assert settings.DEFAULT_DEVICE_SN == "NYU7251800420"

def test_endpoint_protection_unauthorized(client_and_db):
    """Verifica que los endpoints protegidos retornen 401 si no se envía token."""
    client, db, admin = client_and_db
    
    # Intentar acceder a endpoints sensibles sin token
    res_emp = client.get("/api/employees")
    assert res_emp.status_code == 401

    res_att = client.get("/api/attendance")
    assert res_att.status_code == 401

    res_rep = client.get("/api/reports/preview?type=diario&start_date=2026-10-01&end_date=2026-10-02")
    assert res_rep.status_code == 401

    res_raw = client.get("/api/raw-logs")
    assert res_raw.status_code == 401

def test_endpoint_access_with_bearer_token(client_and_db):
    """Verifica acceso exitoso con cabecera Authorization: Bearer."""
    client, db, admin = client_and_db
    token = AuthService.create_access_token({"sub": admin.username, "role": admin.role})
    
    headers = {"Authorization": f"Bearer {token}"}
    res = client.get("/api/employees", headers=headers)
    assert res.status_code == 200
    assert isinstance(res.json(), list)

def test_query_token_rejected_and_cookie_accepted(client_and_db):
    """El token ya no se acepta en la URL (queda en logs); el navegador usa la cookie HttpOnly."""
    client, db, admin = client_and_db
    token = AuthService.create_access_token({"sub": admin.username, "role": admin.role})

    res = client.get(f"/api/employees?token={token}")
    assert res.status_code == 401

    client.cookies.set("bio_session_token", token)
    res_cookie = client.get("/api/employees")
    assert res_cookie.status_code == 200
    assert isinstance(res_cookie.json(), list)
    client.cookies.clear()

def test_adms_optimized_deduplication():
    """Verifica que la deduplicación optimizada por índices inserte registros únicos y descarte duplicados."""
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)
    db = Session()
    
    emp = Employee(employee_code="EMP-900", biometric_pin="900", first_name="Opt", last_name="Test", is_active=True)
    db.add(emp)
    db.add(Device(name="SF Opt", ip_address="192.168.102.150", serial_number="SF-OPT-01", connection_type="adms"))
    db.commit()

    # Protocolo PUSH: PIN \t FECHA \t ESTADO \t VERIFICACIÓN \t WORKCODE
    payload = "900\t2026-10-18 08:00:00\t0\t15\t0\n900\t2026-10-18 17:00:00\t1\t15\t0\n"
    
    # Primera pasada: 2 insertados
    inserted1, reply1 = ZKTecoADMSService.process_cdata(db, "SF-OPT-01", "ATTLOG", payload, "192.168.102.150")
    assert inserted1 == 2
    assert reply1 == "OK:2"

    # Segunda pasada con el mismo payload: 0 insertados (detecta duplicados eficientemente)
    inserted2, reply2 = ZKTecoADMSService.process_cdata(db, "SF-OPT-01", "ATTLOG", payload, "192.168.102.150")
    assert inserted2 == 0
    assert reply2 == "OK:0"

    count = db.query(AttendanceRaw).filter(AttendanceRaw.user_pin == "900").count()
    assert count == 2
    db.close()

def test_zkteco_connector_adms_sync():
    """Verifica que la sincronización de un dispositivo ADMS no intente sockets ni falle con timeout."""
    from unittest.mock import patch
    from app.services.zkteco_connector import ZKTecoConnectorService

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)
    db = Session()

    adms_dev = Device(
        name="SenseFace 2A ADMS Test",
        ip_address="127.0.0.1",
        port=9095,
        comm_key=0,
        connection_type="adms",
        model="SenseFace 2A"
    )
    db.add(adms_dev)
    db.commit()
    db.refresh(adms_dev)

    with patch("app.services.biometric_import_service.BiometricImportService.sync_from_biometric") as mock_sync:
        mock_sync.return_value = {
            "status": "success",
            "departments_synced": 1,
            "employees_created": 0,
            "employees_updated": 1,
            "total_employees": 10,
            "punches_synced": 5,
            "punches_duplicated": 2,
            "message": "OK"
        }

        res = ZKTecoConnectorService.sync_device(db, device_id=adms_dev.id, sync_type="manual")

        assert res.status == "success"
        assert res.records_inserted == 5
        assert res.records_duplicated == 2
        assert res.error_message is None
        assert adms_dev.status == "online"
        assert adms_dev.last_error is None
        mock_sync.assert_called_once()

    db.close()
