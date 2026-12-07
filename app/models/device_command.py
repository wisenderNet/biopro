from sqlalchemy import Column, Integer, String, Text, DateTime, ForeignKey
from sqlalchemy.orm import relationship
from datetime import datetime
from app.database import Base

class DeviceCommand(Base):
    __tablename__ = "device_commands"

    id = Column(Integer, primary_key=True, index=True)
    device_id = Column(Integer, ForeignKey("devices.id"), nullable=True)
    serial_number = Column(String(100), nullable=True, index=True)
    command_type = Column(String(50), nullable=False) # UPDATE_USER, QUERY_USERS, DELETE_USER, CHECK
    command_text = Column(Text, nullable=False)
    status = Column(String(20), default="pending", nullable=False) # pending, sent, executed, failed
    response_code = Column(Integer, nullable=True)
    response_content = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    sent_at = Column(DateTime, nullable=True)
    executed_at = Column(DateTime, nullable=True)

    device = relationship("Device")
