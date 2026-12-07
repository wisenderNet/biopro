import pytest
from datetime import date
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models
from app.main import app
from app.database import Base, get_db
from app.models.user import User
from app.models.employee import Employee
from app.services.auth_service import AuthService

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
        username="admin_test",
        hashed_password=AuthService.get_password_hash("testpass123"),
        full_name="Admin Test",
        role="admin",
        allowed_modules="all",
        is_active=True
    )
    db.add(admin)

    emp = Employee(
        employee_code="EMP-TEST-01",
        biometric_pin="888",
        first_name="ROBERTH",
        last_name="MAXINI",
        is_active=False
    )
    db.add(emp)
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
    
    yield client, db, headers, emp.id
    
    app.dependency_overrides.clear()
    db.close()

def test_activate_employee_endpoint(client_and_db):
    client, db, headers, emp_id = client_and_db
    
    # 1. Verificar estado inicial inactivo
    res = client.get(f"/api/employees?is_active=false", headers=headers)
    assert res.status_code == 200
    emps = res.json()
    assert any(e["id"] == emp_id and e["is_active"] is False for e in emps)

    # 2. Activar empleado
    res_activate = client.post(f"/api/employees/{emp_id}/activate", headers=headers)
    assert res_activate.status_code == 200
    assert "activado exitosamente" in res_activate.json()["message"]

    # 3. Verificar estado posterior activo
    res_after = client.get(f"/api/employees?is_active=true", headers=headers)
    assert res_after.status_code == 200
    active_emps = res_after.json()
    assert any(e["id"] == emp_id and e["is_active"] is True for e in active_emps)
