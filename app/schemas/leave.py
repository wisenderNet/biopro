from pydantic import BaseModel, ConfigDict, field_validator, model_validator
from typing import Optional
from datetime import date, datetime

LEAVE_TYPES = ("vacaciones", "medico", "personal", "calamidad", "maternidad", "paternidad", "comision", "otro")
LEAVE_STATUSES = ("approved", "pending", "rejected")


class LeaveCreate(BaseModel):
    employee_id: int
    leave_type: str
    start_date: date
    end_date: date
    reason: Optional[str] = None
    status: str = "approved"

    @field_validator("leave_type")
    @classmethod
    def _type(cls, v: str) -> str:
        v = (v or "").strip().lower()
        if v not in LEAVE_TYPES:
            raise ValueError(f"Tipo de permiso no válido. Use: {', '.join(LEAVE_TYPES)}")
        return v

    @field_validator("status")
    @classmethod
    def _status(cls, v: str) -> str:
        v = (v or "").strip().lower()
        if v not in LEAVE_STATUSES:
            raise ValueError("Estado no válido. Use: approved, pending o rejected")
        return v

    @model_validator(mode="after")
    def _range(self):
        if self.end_date < self.start_date:
            raise ValueError("La fecha de fin no puede ser anterior a la fecha de inicio.")
        if (self.end_date - self.start_date).days > 366:
            raise ValueError("Un permiso no puede superar 366 días.")
        return self


class LeaveUpdate(BaseModel):
    leave_type: Optional[str] = None
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    reason: Optional[str] = None
    status: Optional[str] = None


class LeaveOut(BaseModel):
    id: int
    employee_id: int
    employee_name: Optional[str] = None
    leave_type: str
    start_date: date
    end_date: date
    reason: Optional[str] = None
    status: str
    approved_by: Optional[str] = None
    created_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)
