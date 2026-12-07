from sqlalchemy import Column, Integer, String, Boolean, DateTime, Date, ForeignKey, Text, UniqueConstraint
from sqlalchemy.orm import relationship
from datetime import datetime
from app.database import Base

class AttendanceProcessed(Base):
    __tablename__ = "attendance_processed"

    id = Column(Integer, primary_key=True, index=True)
    employee_id = Column(Integer, ForeignKey("employees.id", ondelete="CASCADE"), nullable=False, index=True)
    date = Column(Date, nullable=False, index=True)
    shift_id = Column(Integer, ForeignKey("shifts.id", ondelete="SET NULL"), nullable=True)
    
    first_check_in = Column(DateTime, nullable=True)
    last_check_out = Column(DateTime, nullable=True)
    break_out = Column(DateTime, nullable=True)
    break_in = Column(DateTime, nullable=True)
    break_minutes = Column(Integer, default=0, nullable=False) # Minutos de almuerzo/comida efectivamente descontados
    
    total_worked_minutes = Column(Integer, default=0, nullable=False)
    regular_minutes = Column(Integer, default=0, nullable=False)
    late_minutes = Column(Integer, default=0, nullable=False)
    early_departure_minutes = Column(Integer, default=0, nullable=False)
    overtime_day_minutes = Column(Integer, default=0, nullable=False)
    overtime_night_minutes = Column(Integer, default=0, nullable=False)
    
    # Desglose porcentual oficial según normativa y política operativa
    overtime_25_minutes = Column(Integer, default=0, nullable=False) # Sobretiempo en días ordinarios > 8h
    overtime_50_minutes = Column(Integer, default=0, nullable=False) # Sobretiempo fin de semana diurno
    overtime_100_minutes = Column(Integer, default=0, nullable=False) # Sobretiempo fin de semana / feriados
    day_type = Column(String(30), default="regular", nullable=False) # 'regular', 'weekend', 'holiday'
    origin_reference = Column(String(150), default="Día Regular", nullable=True) # ej. "Feriado: 10 de Agosto", "Fin de Semana (Domingo)"
    
    # Status: 'present', 'late', 'early_departure', 'absent', 'missing_punch', 'holiday', 'leave', 'rest_day'
    status = Column(String(30), default="absent", nullable=False, index=True)
    
    is_manually_corrected = Column(Boolean, default=False, nullable=False)
    notes = Column(Text, nullable=True)
    
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    __table_args__ = (
        UniqueConstraint('employee_id', 'date', name='uq_employee_date_attendance'),
    )

    employee = relationship("Employee", back_populates="processed_attendances")
    shift = relationship("Shift", back_populates="processed_attendances")
    corrections = relationship("AttendanceCorrection", back_populates="attendance_processed", cascade="all, delete-orphan")


class AttendanceCorrection(Base):
    __tablename__ = "attendance_corrections"

    id = Column(Integer, primary_key=True, index=True)
    attendance_processed_id = Column(Integer, ForeignKey("attendance_processed.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    field_changed = Column(String(50), nullable=False) # e.g. "first_check_in", "status", "late_minutes"
    old_value = Column(String(255), nullable=True)
    new_value = Column(String(255), nullable=True)
    reason = Column(Text, nullable=False) # Justificación obligatoria de la auditoría
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    attendance_processed = relationship("AttendanceProcessed", back_populates="corrections")
    user = relationship("User")
