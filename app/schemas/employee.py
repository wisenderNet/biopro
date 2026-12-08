from pydantic import BaseModel, ConfigDict
from typing import Optional
from datetime import date, datetime
from app.schemas.department import DepartmentOut

class EmployeeBase(BaseModel):
    employee_code: Optional[str] = None
    biometric_pin: Optional[str] = None
    first_name: str
    last_name: str
    document_id: Optional[str] = None
    department_id: Optional[int] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    position: Optional[str] = None
    hire_date: Optional[date] = None
    is_active: bool = True
    generates_holiday_overtime: bool = False
    photo_url: Optional[str] = None
    has_fingerprint: bool = False
    has_face: bool = False

class EmployeeCreate(EmployeeBase):
    pass

class EmployeeUpdate(BaseModel):
    employee_code: Optional[str] = None
    biometric_pin: Optional[str] = None
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    document_id: Optional[str] = None
    department_id: Optional[int] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    position: Optional[str] = None
    hire_date: Optional[date] = None
    is_active: Optional[bool] = None
    generates_holiday_overtime: Optional[bool] = None
    photo_url: Optional[str] = None
    has_fingerprint: Optional[bool] = None
    has_face: Optional[bool] = None

class EmployeeShiftSummary(BaseModel):
    id: int
    name: str
    code: Optional[str] = None
    is_overnight: Optional[bool] = False
    entry_time: Optional[str] = None
    exit_time: Optional[str] = None

class EmployeeOut(EmployeeBase):
    id: int
    employee_code: str
    biometric_pin: str
    full_name: str
    created_at: datetime
    deactivated_at: Optional[datetime] = None
    device_blocked: bool = False
    department: Optional[DepartmentOut] = None
    assigned_shifts: list[EmployeeShiftSummary] = []

    model_config = ConfigDict(from_attributes=True)

class EmployeeImportResult(BaseModel):
    total_processed: int
    imported_count: int
    updated_count: int
    errors: list[str]
