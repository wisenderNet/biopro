from sqlalchemy import Column, Integer, String, Boolean, DateTime, Date, ForeignKey
from sqlalchemy.orm import relationship
from datetime import datetime
from app.database import Base

class Employee(Base):
    __tablename__ = "employees"

    id = Column(Integer, primary_key=True, index=True)
    employee_code = Column(String(50), unique=True, index=True, nullable=False) # Código interno de la empresa
    biometric_pin = Column(String(50), unique=True, index=True, nullable=False) # ID / PIN registrado en el SenseFace 2A
    first_name = Column(String(100), nullable=False)
    last_name = Column(String(100), nullable=False)
    document_id = Column(String(50), unique=True, index=True, nullable=True) # Cédula / DNI / Pasaporte
    department_id = Column(Integer, ForeignKey("departments.id"), nullable=True)
    email = Column(String(100), nullable=True)
    phone = Column(String(50), nullable=True)
    position = Column(String(100), nullable=True)
    hire_date = Column(Date, nullable=True)
    is_active = Column(Boolean, default=True, nullable=False)
    generates_holiday_overtime = Column(Boolean, default=False, nullable=False)
    photo_url = Column(String(255), nullable=True)
    has_fingerprint = Column(Boolean, default=False, nullable=False)
    has_face = Column(Boolean, default=False, nullable=False)
    # Fecha y hora local (Ecuador) en que se dio de baja en BioControl. Las marcaciones posteriores
    # de su PIN se retienen para revisión y la sincronización con el biométrico no lo reactiva.
    deactivated_at = Column(DateTime, nullable=True)
    # True cuando la baja segura ya se aplicó en el equipo (usuario sin huellas, PIN ocupado)
    device_blocked = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    department = relationship("Department", back_populates="employees")
    raw_attendances = relationship("AttendanceRaw", back_populates="employee")
    processed_attendances = relationship("AttendanceProcessed", back_populates="employee")
    shifts = relationship("EmployeeShift", back_populates="employee")
    leaves = relationship("Leave", back_populates="employee")

    @property
    def full_name(self):
        return f"{self.first_name} {self.last_name}".strip()

    @property
    def assigned_shifts(self):
        result = []
        for es in self.shifts:
            if es.is_active and es.shift:
                s = es.shift
                result.append({
                    "id": s.id,
                    "name": s.name,
                    "code": s.code,
                    "is_overnight": s.is_overnight,
                    "entry_time": s.entry_time.strftime("%H:%M") if s.entry_time else None,
                    "exit_time": s.exit_time.strftime("%H:%M") if s.exit_time else None,
                })
        return result
