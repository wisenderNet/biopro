from datetime import datetime
from sqlalchemy import Column, Integer, String, Text, DateTime, ForeignKey
from app.database import Base


class BiometricTemplateBackup(Base):
    """Copia de las plantillas (huella, rostro, palma) de un empleado dado de baja.

    Al desactivar a un empleado sus plantillas se borran del equipo y de BioAccess para que no pueda
    marcar, pero el usuario y su PIN se quedan en el equipo. Al reactivarlo se devuelven desde aquí.
    """
    __tablename__ = "biometric_template_backups"

    id = Column(Integer, primary_key=True, index=True)
    employee_id = Column(Integer, ForeignKey("employees.id", ondelete="CASCADE"), nullable=False, index=True)
    biometric_pin = Column(String(50), nullable=False, index=True)
    source_table = Column(String(64), nullable=False, default="pers_biotemplate")
    row_data = Column(Text, nullable=False)  # fila original de BioAccess en JSON
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
