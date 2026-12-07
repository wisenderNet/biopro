from sqlalchemy import Column, Integer, String, Date, DateTime, Text, ForeignKey
from datetime import datetime
from app.database import Base


class PayrollPeriod(Base):
    """
    Período de nómina cerrado. Mientras un período esté cerrado, el motor de asistencia
    no recalcula ni modifica registros cuyas fechas caen dentro del rango.
    """
    __tablename__ = "payroll_periods"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(100), nullable=False)  # ej. "Noviembre 2026"
    start_date = Column(Date, nullable=False, index=True)
    end_date = Column(Date, nullable=False, index=True)
    closed_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    closed_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    notes = Column(Text, nullable=True)
