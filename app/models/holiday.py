from sqlalchemy import Column, Integer, String, Date, Boolean, DateTime
from datetime import datetime
from app.database import Base

class Holiday(Base):
    __tablename__ = "holidays"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(100), nullable=False) # ej. "Año Nuevo", "Día del Trabajo"
    date = Column(Date, unique=True, nullable=False, index=True)
    is_recurring = Column(Boolean, default=False) # Se repite cada año en el mismo día/mes
    created_at = Column(DateTime, default=datetime.utcnow)
