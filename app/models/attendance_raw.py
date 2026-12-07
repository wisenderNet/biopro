from sqlalchemy import Column, Integer, String, DateTime, Text, ForeignKey, UniqueConstraint
from sqlalchemy.orm import relationship
from datetime import datetime
from app.database import Base

class AttendanceRaw(Base):
    __tablename__ = "attendance_raw"

    id = Column(Integer, primary_key=True, index=True)
    device_id = Column(Integer, ForeignKey("devices.id", ondelete="SET NULL"), nullable=True, index=True)
    user_pin = Column(String(50), nullable=False, index=True) # PIN emitido por el terminal biométrico
    employee_id = Column(Integer, ForeignKey("employees.id", ondelete="SET NULL"), nullable=True, index=True)
    timestamp = Column(DateTime, nullable=False, index=True)
    punch_state = Column(Integer, default=0, nullable=False) # 0: Check-In, 1: Check-Out, 2: Salida Break, 3: Entrada Break, 4: Entrada Extra, 5: Salida Extra
    verify_type = Column(Integer, default=15) # 15: Rostro (Face), 1: Huella, 3: Contraseña, 4: Tarjeta RFID
    work_code = Column(String(20), default="0")
    source = Column(String(50), default="pull_zkteco", nullable=False) # 'pull_zkteco', 'push_adms', 'usb_import', 'manual'
    raw_line = Column(Text, nullable=True) # Cadena original cruda (trazabilidad forense)
    sync_history_id = Column(Integer, ForeignKey("sync_history.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    __table_args__ = (
        UniqueConstraint('user_pin', 'timestamp', 'punch_state', name='uq_raw_punch_record'),
    )

    device = relationship("Device", back_populates="raw_attendances")
    employee = relationship("Employee", back_populates="raw_attendances")
