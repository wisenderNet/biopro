import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.database import Base, get_db
from app.models.user import User
from app.services.auth_service import AuthService

@pytest.fixture
def rbac_client_and_db():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool
    )
    Base.metadata.create_all(bind=engine)
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    
    db = TestingSessionLocal()
    
    # 1. Crear usuario Administrador
    admin = User(
        username="admin",
        hashed_password=AuthService.get_password_hash("admin123"),
        full_name="Administrador General",
        role="admin",
        allowed_modules="all",
        is_active=True
    )
    # 2. Crear usuario Operador con acceso únicamente a 'attendance' y 'reports'
    operator = User(
        username="operador_asistencia",
        hashed_password=AuthService.get_password_hash("operador123"),
        full_name="Operador de Asistencia",
        role="user",
        allowed_modules="attendance,reports",
        is_active=True
    )
    db.add(admin)
    db.add(operator)
    db.commit()
    db.refresh(admin)
    db.refresh(operator)

    def override_get_db():
        session = TestingSessionLocal()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)
    
    yield client, db, admin, operator
    
    app.dependency_overrides.clear()
    db.close()

def test_admin_list_users(rbac_client_and_db):
    client, db, admin, operator = rbac_client_and_db
    admin_token = AuthService.create_access_token({"sub": admin.username, "role": admin.role})
    
    response = client.get("/api/auth/users", headers={"Authorization": f"Bearer {admin_token}"})
    assert response.status_code == 200
    users = response.json()
    assert len(users) == 2
    usernames = [u["username"] for u in users]
    assert "admin" in usernames
    assert "operador_asistencia" in usernames

def test_admin_creates_new_user_with_restricted_modules(rbac_client_and_db):
    client, db, admin, _ = rbac_client_and_db
    admin_token = AuthService.create_access_token({"sub": admin.username, "role": admin.role})
    
    new_user_payload = {
        "username": "supervisor_turnos",
        "password": "turnopassword456",
        "full_name": "Supervisor de Turnos y Personal",
        "email": "turnos@empresa.com",
        "role": "user",
        "allowed_modules": "shifts,employees",
        "is_active": True
    }
    response = client.post("/api/auth/users", json=new_user_payload, headers={"Authorization": f"Bearer {admin_token}"})
    assert response.status_code == 200
    data = response.json()
    assert data["username"] == "supervisor_turnos"
    assert data["role"] == "user"
    assert data["allowed_modules"] == "shifts,employees"

    # Verificar que el usuario recién creado pueda loguearse
    login_res = client.post("/api/auth/login", json={"username": "supervisor_turnos", "password": "turnopassword456"})
    assert login_res.status_code == 200
    token_data = login_res.json()
    assert "access_token" in token_data

def test_operator_allowed_modules_access(rbac_client_and_db):
    client, db, _, operator = rbac_client_and_db
    op_token = AuthService.create_access_token({"sub": operator.username, "role": operator.role})
    
    # Debe poder acceder a Attendance (módulo permitido)
    att_res = client.get("/api/attendance", headers={"Authorization": f"Bearer {op_token}"})
    assert att_res.status_code == 200

    # Debe poder acceder a Reports (módulo permitido)
    rep_res = client.get("/api/reports/preview?type=diario&start_date=2026-10-01&end_date=2026-10-19", headers={"Authorization": f"Bearer {op_token}"})
    assert rep_res.status_code == 200

def test_operator_forbidden_from_restricted_modules(rbac_client_and_db):
    client, db, _, operator = rbac_client_and_db
    op_token = AuthService.create_access_token({"sub": operator.username, "role": operator.role})
    
    # 1. No debe poder acceder a Terminales Biométricos (devices)
    dev_res = client.get("/api/devices", headers={"Authorization": f"Bearer {op_token}"})
    assert dev_res.status_code == 403
    assert "Acceso denegado" in dev_res.json()["detail"]

    # 2. No debe poder acceder a Empleados (employees)
    emp_res = client.get("/api/employees", headers={"Authorization": f"Bearer {op_token}"})
    assert emp_res.status_code == 403

    # 3. No debe poder acceder a Turnos (shifts)
    shift_res = client.get("/api/shifts", headers={"Authorization": f"Bearer {op_token}"})
    assert shift_res.status_code == 403

    # 4. No debe poder acceder a Marcaciones Crudas (raw_logs)
    raw_res = client.get("/api/raw-logs", headers={"Authorization": f"Bearer {op_token}"})
    assert raw_res.status_code == 403

    # 5. No debe poder acceder a Gestión de Usuarios (solo Admin)
    user_res = client.get("/api/auth/users", headers={"Authorization": f"Bearer {op_token}"})
    assert user_res.status_code == 403

def test_admin_updates_operator_permissions(rbac_client_and_db):
    client, db, admin, operator = rbac_client_and_db
    admin_token = AuthService.create_access_token({"sub": admin.username, "role": admin.role})
    op_token = AuthService.create_access_token({"sub": operator.username, "role": operator.role})

    # Inicialmente no tiene acceso a employees
    assert client.get("/api/employees", headers={"Authorization": f"Bearer {op_token}"}).status_code == 403

    # Admin actualiza permisos del operador para incluir 'employees'
    update_res = client.put(
        f"/api/auth/users/{operator.id}",
        json={"allowed_modules": "attendance,reports,employees"},
        headers={"Authorization": f"Bearer {admin_token}"}
    )
    assert update_res.status_code == 200
    assert update_res.json()["allowed_modules"] == "attendance,reports,employees"

    # Ahora el operador sí puede acceder a employees
    assert client.get("/api/employees", headers={"Authorization": f"Bearer {op_token}"}).status_code == 200

def test_protection_against_deactivating_core_admin(rbac_client_and_db):
    client, db, admin, _ = rbac_client_and_db
    admin_token = AuthService.create_access_token({"sub": admin.username, "role": admin.role})

    # 1. Un admin no puede desactivar su propia cuenta activa
    res_self = client.delete(f"/api/auth/users/{admin.id}", headers={"Authorization": f"Bearer {admin_token}"})
    assert res_self.status_code == 400
    assert "No puedes desactivar tu propia cuenta activa" in res_self.json()["detail"]

    # 2. Crear un segundo admin para intentar desactivar al superadmin principal 'admin'
    admin2 = User(
        username="admin_secundario",
        hashed_password=AuthService.get_password_hash("admin2pass"),
        full_name="Admin Secundario",
        role="admin",
        allowed_modules="all",
        is_active=True
    )
    db.add(admin2)
    db.commit()
    db.refresh(admin2)

    admin2_token = AuthService.create_access_token({"sub": admin2.username, "role": admin2.role})
    res_core = client.delete(f"/api/auth/users/{admin.id}", headers={"Authorization": f"Bearer {admin2_token}"})
    assert res_core.status_code == 400
    assert "No se puede desactivar al administrador principal" in res_core.json()["detail"]
