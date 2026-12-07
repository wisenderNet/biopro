from sqlalchemy import Column, Integer, String, Boolean, DateTime, Text
from sqlalchemy.orm import relationship
from datetime import datetime
from app.database import Base

class Device(Base):
    __tablename__ = "devices"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(100), nullable=False) # ej. "Entrada Principal - SenseFace 2A"
    ip_address = Column(String(50), nullable=False, index=True) # ej. 192.168.102.220
    port = Column(Integer, default=4370, nullable=False)
    comm_key = Column(Integer, default=0, nullable=False) # Clave de comunicación ZKTeco (default 0)
    connection_type = Column(String(20), default="pull", nullable=False) # 'pull' (TCP/UDP 4370), 'adms' (Push HTTP), 'virtual'
    status = Column(String(20), default="offline", nullable=False) # 'online', 'offline', 'error'
    model = Column(String(100), default="SenseFace 2A", nullable=False)
    serial_number = Column(String(100), nullable=True)
    firmware_version = Column(String(100), nullable=True)
    mac_address = Column(String(50), nullable=True)
    user_count = Column(Integer, default=0)
    finger_count = Column(Integer, default=0)
    face_count = Column(Integer, default=0)
    record_count = Column(Integer, default=0)
    last_sync_at = Column(DateTime, nullable=True)
    last_error = Column(Text, nullable=True)
    auto_sync_enabled = Column(Boolean, default=True)
    # ADMS: solo los equipos habilitados pueden enviar marcaciones o recibir comandos
    is_enabled = Column(Boolean, default=True, nullable=False)
    sync_interval_minutes = Column(Integer, default=5)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    sync_histories = relationship("SyncHistory", back_populates="device", cascade="all, delete-orphan")
    raw_attendances = relationship("AttendanceRaw", back_populates="device")
