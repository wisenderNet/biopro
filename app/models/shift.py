from sqlalchemy import Column, Integer, String, Boolean, DateTime, Time, Date, ForeignKey, Float
from sqlalchemy.orm import relationship
from datetime import datetime
from app.database import Base

class Shift(Base):
    __tablename__ = "shifts"

    id = Column(Integer, primary_key=True, index=True)
    code = Column(String(50), unique=True, index=True, nullable=False) # ej. "MANANA", "NOCHE_ROT", "OFICINA_8_17"
    name = Column(String(100), nullable=False) # ej. "Turno Oficina Central (08:00 - 17:00)"
    shift_type = Column(String(30), default="fixed", nullable=False) # 'fixed', 'night', 'flexible', 'rotative'
    
    # Horario principal
    entry_time = Column(Time, nullable=False) # ej. 08:00:00
    exit_time = Column(Time, nullable=False)  # ej. 17:00:00
    
    # Tolerancias y Gracia
    grace_period_minutes = Column(Integer, default=5, nullable=False) # Minutos de gracia sin marcar atraso
    late_tolerance_minutes = Column(Integer, default=30, nullable=False) # Límite máximo antes de considerar falta
    early_departure_tolerance_minutes = Column(Integer, default=5, nullable=False) # Tolerancia de salida anticipada
    
    # Almuerzo / Descanso
    has_break = Column(Boolean, default=True)
    break_start = Column(Time, nullable=True) # ej. 13:00:00
    break_end = Column(Time, nullable=True)   # ej. 14:00:00
    break_duration_minutes = Column(Integer, default=60) # Minutos de almuerzo/comida oficial
    unmarked_break_penalty_minutes = Column(Integer, default=None, nullable=True) # Descuento si no marca almuerzo (si es None, hereda break_duration_minutes)
    
    # Turno nocturno (cruza la medianoche: ej. 22:00 -> 06:00 del día siguiente)
    is_overnight = Column(Boolean, default=False, nullable=False)
    
    # Criterios de Jornada y Horas
    expected_work_minutes = Column(Integer, default=480, nullable=False) # 8 horas = 480 min
    generates_overtime = Column(Boolean, default=True, nullable=False) # Si calcula o no horas extras tras cumplir la jornada
    min_minutes_half_day = Column(Integer, default=240, nullable=False)  # 4 horas
    
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    employee_shifts = relationship("EmployeeShift", back_populates="shift")
    processed_attendances = relationship("AttendanceProcessed", back_populates="shift")

    @property
    def assigned_count(self) -> int:
        return len([es for es in self.employee_shifts if es.is_active])


class EmployeeShift(Base):
    __tablename__ = "employee_shifts"

    id = Column(Integer, primary_key=True, index=True)
    employee_id = Column(Integer, ForeignKey("employees.id", ondelete="CASCADE"), nullable=False, index=True)
    shift_id = Column(Integer, ForeignKey("shifts.id", ondelete="RESTRICT"), nullable=False, index=True)
    effective_from = Column(Date, nullable=False) # Fecha desde cuando rige el turno
    effective_to = Column(Date, nullable=True)   # Fecha fin o null si es indefinido
    days_of_week = Column(String(50), default="1,2,3,4,5", nullable=False) # 1=Lunes, 2=Martes, ..., 7=Domingo
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    employee = relationship("Employee", back_populates="shifts")
    shift = relationship("Shift", back_populates="employee_shifts")
