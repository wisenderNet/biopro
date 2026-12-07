from sqlalchemy import Column, Integer, String, DateTime, Text, ForeignKey
from sqlalchemy.orm import relationship
from datetime import datetime
from app.database import Base

class SyncHistory(Base):
    __tablename__ = "sync_history"

    id = Column(Integer, primary_key=True, index=True)
    device_id = Column(Integer, ForeignKey("devices.id", ondelete="SET NULL"), nullable=True)
    started_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    finished_at = Column(DateTime, nullable=True)
    status = Column(String(20), default="running", nullable=False) # 'success', 'error', 'partial', 'running'
    sync_type = Column(String(20), default="manual", nullable=False) # 'manual', 'auto', 'adms', 'file'
    records_fetched = Column(Integer, default=0)
    records_inserted = Column(Integer, default=0)
    records_duplicated = Column(Integer, default=0)
    error_message = Column(Text, nullable=True)

    device = relationship("Device", back_populates="sync_histories")
