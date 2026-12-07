import pytest
from datetime import datetime
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
import app.models  # noqa: F401
from app.models.device import Device
from app.models.device_command import DeviceCommand
from app.models.employee import Employee
from app.models.attendance_raw import AttendanceRaw
from app.services.zkteco_adms import ZKTecoADMSService, ADMSRejected


@pytest.fixture
def test_db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)
    session = Session()
    session.add(Device(name="SenseFace Test", ip_address="192.168.102.220", serial_number="SF2A-TEST-999",
                       connection_type="adms", is_enabled=True))
    session.commit()
    yield session
    session.close()


def test_adms_push_tab_separated(test_db):
    """Formato PUSH real: PIN, FECHA, ESTADO (punch_state), VERIFICACIÓN (verify_type), WORKCODE."""
    emp = Employee(employee_code="EMP-050", biometric_pin="50", first_name="Lucas", last_name="Mora", is_active=True)
    test_db.add(emp)
    test_db.commit()

    raw_payload = "50\t2026-10-16 08:02:15\t0\t15\t0\n50\t2026-10-16 17:05:00\t1\t15\t0\n"
    count, reply = ZKTecoADMSService.process_cdata(test_db, "SF2A-TEST-999", "ATTLOG", raw_payload, "192.168.102.220")

    assert count == 2
    assert reply == "OK:2"
    records = test_db.query(AttendanceRaw).filter(AttendanceRaw.user_pin == "50").order_by(AttendanceRaw.timestamp).all()
    assert len(records) == 2
    assert records[0].employee_id == emp.id
    assert records[0].source == "push_adms"
    assert records[0].punch_state == 0 and records[1].punch_state == 1
    assert records[0].verify_type == 15


def test_adms_push_deduplication(test_db):
    raw_payload = "99\t2026-10-16 09:00:00\t0\t15\t0\n"
    count1, _ = ZKTecoADMSService.process_cdata(test_db, "SF2A-TEST-999", "ATTLOG", raw_payload, "192.168.102.220")
    assert count1 == 1
    count2, _ = ZKTecoADMSService.process_cdata(test_db, "SF2A-TEST-999", "ATTLOG", raw_payload, "192.168.102.220")
    assert count2 == 0
    assert test_db.query(AttendanceRaw).filter(AttendanceRaw.user_pin == "99").count() == 1


def test_adms_dedup_across_sources_ignores_punch_state(test_db):
    """La misma marcación ya importada desde BioAccess con otro estado no se duplica por ADMS."""
    test_db.add(AttendanceRaw(user_pin="77", timestamp=datetime(2026, 10, 16, 8, 0, 0), punch_state=0,
                              source="biometric_sync"))
    test_db.commit()
    count, _ = ZKTecoADMSService.process_cdata(test_db, "SF2A-TEST-999", "ATTLOG",
                                               "77\t2026-10-16 08:00:00\t4\t1\t0\n", "192.168.102.220")
    assert count == 0
    assert test_db.query(AttendanceRaw).filter(AttendanceRaw.user_pin == "77").count() == 1


def test_adms_unknown_serial_is_rejected_and_left_pending(test_db):
    with pytest.raises(ADMSRejected):
        ZKTecoADMSService.process_cdata(test_db, "FAKE123", "ATTLOG", "5\t2026-12-07 08:00:00\t0\t15\n", "10.0.0.9")
    assert test_db.query(AttendanceRaw).count() == 0
    pending = test_db.query(Device).filter(Device.serial_number == "FAKE123").one()
    assert pending.is_enabled is False
    assert pending.status == "pending"


def test_adms_pull_device_ip_not_overwritten(test_db):
    test_db.add(Device(name="Pull", ip_address="192.168.102.50", serial_number="PULL-1", connection_type="pull"))
    test_db.commit()
    ZKTecoADMSService.get_or_create_device_by_sn(test_db, "PULL-1", "10.0.0.99")
    dev = test_db.query(Device).filter(Device.serial_number == "PULL-1").one()
    assert dev.ip_address == "192.168.102.50"


def test_adms_http_endpoints_do_not_leak_commands():
    from fastapi.testclient import TestClient
    from sqlalchemy.pool import StaticPool
    from app.main import app
    from app.database import get_db

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    S = sessionmaker(bind=engine)
    db = S()
    db.add(Device(name="Real", ip_address="192.168.102.220", serial_number="NYU-REAL", connection_type="adms"))
    db.add(DeviceCommand(serial_number="NYU-REAL", command_type="UPDATE_USER",
                         command_text="DATA UPDATE USERINFO PIN=5\tName=Gerente", status="pending"))
    db.add(DeviceCommand(serial_number=None, command_type="UPDATE_USER",
                         command_text="DATA UPDATE USERINFO PIN=6\tName=Huerfano", status="pending"))
    db.commit()

    def _db():
        s = S()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _db
    try:
        client = TestClient(app)
        r = client.get("/iclock/getrequest")
        assert r.status_code == 403
        r = client.get("/iclock/getrequest?SN=OTRO")
        assert r.status_code == 403
        r = client.post("/iclock/cdata?SN=OTRO&table=ATTLOG", content="5\t2026-12-07 08:00:00\t0\t15\n")
        assert r.status_code == 403
        r = client.get("/iclock/getrequest?SN=NYU-REAL")
        assert r.status_code == 200
        assert "Gerente" in r.text and "Huerfano" not in r.text
    finally:
        app.dependency_overrides.clear()
        db.close()
