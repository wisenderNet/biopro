import pytest
from datetime import date
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from fastapi.testclient import TestClient

from app.database import Base, get_db
from app.main import app
from app.models.company_setting import CompanySetting
from app.models.user import User
from app.services.auth_service import AuthService
from app.services.report_generator import ReportGeneratorService

@pytest.fixture
def settings_db():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool
    )
    Base.metadata.create_all(bind=engine)
    TestingSession = sessionmaker(bind=engine)
    db = TestingSession()

    # Crear usuario admin
    admin = User(
        id=1,
        username="admin",
        hashed_password=AuthService.get_password_hash("admin123"),
        full_name="Administrador del Sistema",
        role="admin",
        is_active=True
    )
    db.add(admin)
    db.commit()

    yield db
    db.close()

def test_company_setting_model_singleton(settings_db):
    """Verifica que CompanySetting.get_settings retorna o crea el registro con id=1."""
    db = settings_db
    setting = CompanySetting.get_settings(db)
    assert setting.id == 1
    assert setting.company_name == "BioControl - SenseFace 2A"

    # Segunda llamada retorna el mismo registro
    setting.company_name = "Corporación Global S.A."
    db.commit()

    setting2 = CompanySetting.get_settings(db)
    assert setting2.company_name == "Corporación Global S.A."

def test_settings_api_endpoints(settings_db):
    """Verifica endpoints públicos y privados de /api/settings."""
    db = settings_db

    def override_get_db():
        try:
            yield db
        finally:
            pass

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)

    try:
        # 1. Endpoint público
        res_pub = client.get("/api/settings/public")
        assert res_pub.status_code == 200
        data_pub = res_pub.json()
        assert "company_name" in data_pub

        # 2. Login como admin
        login_res = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert login_res.status_code == 200
        token = login_res.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}

        # 3. GET /api/settings autenticado
        res_get = client.get("/api/settings", headers=headers)
        assert res_get.status_code == 200
        assert res_get.json()["id"] == 1

        # 4. PUT /api/settings para actualizar marca
        update_payload = {
            "company_name": "Industrias del Pacífico S.A.",
            "tax_id": "0998877665001",
            "phone": "04-2555555",
            "email": "talento@industrias.com",
            "address": "Parque Industrial Km 10",
            "report_header": "División de Recursos Humanos y Nómina",
            "report_footer": "Documento estrictamente confidencial.",
            "report_signatures": True,
            "signature_1_title": "Elaborado por (RRHH)",
            "signature_2_title": "Revisado por (Operaciones)",
            "signature_3_title": "Aprobado por (Gerencia General)"
        }
        res_put = client.put("/api/settings", json=update_payload, headers=headers)
        assert res_put.status_code == 200
        updated = res_put.json()
        assert updated["company_name"] == "Industrias del Pacífico S.A."
        assert updated["tax_id"] == "0998877665001"
        assert updated["report_signatures"] is True

        # 5. Comprobar que endpoint público refleja el nuevo nombre
        res_pub2 = client.get("/api/settings/public")
        assert res_pub2.json()["company_name"] == "Industrias del Pacífico S.A."

        # 6. Comprobar reportes con branding y firmas
        rep_data = {
            "title": "Reporte de Asistencia",
            "headers": ["Fecha", "Empleado", "Horas Normal", "Ext 100%"],
            "rows": [["2026-11-01", "Perez, Juan", "8.0 hrs", "2.0 hrs"]],
            "start_date": "2026-11-01",
            "end_date": "2026-11-01",
            "total_records": 1,
            "company": {
                "name": "Industrias del Pacífico S.A.",
                "tax_id": "0998877665001",
                "report_header": "División de Recursos Humanos",
                "report_footer": "Documento estrictamente confidencial.",
                "report_signatures": True,
                "signature_1_title": "Elaborado por (RRHH)",
                "signature_2_title": "Revisado por (Operaciones)",
                "signature_3_title": "Aprobado por (Gerencia General)"
            }
        }

        pdf_bytes = ReportGeneratorService.export_to_pdf(rep_data)
        assert pdf_bytes.getvalue().startswith(b"%PDF")

        excel_bytes = ReportGeneratorService.export_to_excel(rep_data)
        assert len(excel_bytes.getvalue()) > 100

    finally:
        app.dependency_overrides.clear()
