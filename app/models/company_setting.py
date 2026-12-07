from sqlalchemy import Column, Integer, String, Boolean, DateTime
from datetime import datetime
from app.database import Base

class CompanySetting(Base):
    __tablename__ = "company_settings"

    id = Column(Integer, primary_key=True, default=1)
    company_name = Column(String(200), default="BioControl - SenseFace 2A", nullable=False)
    tax_id = Column(String(50), nullable=True)  # RUC / Identificación fiscal
    address = Column(String(255), nullable=True)
    phone = Column(String(50), nullable=True)
    email = Column(String(100), nullable=True)

    # Identidad Visual / Branding
    logo_url = Column(String(255), nullable=True)
    favicon_url = Column(String(255), nullable=True)

    # Membretes y Personalización de Reportes
    report_header = Column(String(255), default="Departamento de Talento Humano - Control de Asistencia y Nómina", nullable=True)
    report_footer = Column(String(255), default="Documento oficial generado por BioControl. Uso confidencial y reservado.", nullable=True)
    report_signatures = Column(Boolean, default=False, nullable=False)
    signature_1_title = Column(String(100), default="Elaborado por (RRHH)", nullable=True)
    signature_2_title = Column(String(100), default="Revisado por (Jefatura)", nullable=True)
    signature_3_title = Column(String(100), default="Aprobado por (Gerencia)", nullable=True)

    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    @classmethod
    def get_settings(cls, db):
        """Retorna el registro singleton de configuración de empresa, creándolo si no existe."""
        setting = db.query(cls).filter(cls.id == 1).first()
        if not setting:
            setting = cls(
                id=1,
                company_name="BioControl - SenseFace 2A",
                report_header="Departamento de Talento Humano - Control de Asistencia y Nómina",
                report_footer="Documento oficial generado por BioControl. Uso confidencial y reservado.",
                report_signatures=False
            )
            db.add(setting)
            db.commit()
            db.refresh(setting)
        return setting
