from pydantic import BaseModel, ConfigDict
from typing import Optional, List
from datetime import datetime, date, time
from app.schemas.employee import EmployeeOut
from app.schemas.shift import ShiftOut

class AttendanceRawOut(BaseModel):
    id: int
    device_id: Optional[int] = None
    user_pin: str
    employee_id: Optional[int] = None
    timestamp: datetime
    punch_state: int
    verify_type: int
    work_code: Optional[str] = None
    source: str
    created_at: datetime
    employee: Optional[EmployeeOut] = None
    # Cómo usó el cálculo esta marcación (no depende de la etiqueta del equipo)
    interpreted_role: Optional[str] = None
    interpreted_label: Optional[str] = None
    device_state_label: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)

class AttendanceProcessRequest(BaseModel):
    start_date: date
    end_date: date
    employee_id: Optional[int] = None
    department_id: Optional[int] = None

class AttendanceProcessedOut(BaseModel):
    id: int
    employee_id: int
    date: date
    shift_id: Optional[int] = None
    first_check_in: Optional[datetime] = None
    last_check_out: Optional[datetime] = None
    break_out: Optional[datetime] = None
    break_in: Optional[datetime] = None
    break_minutes: int = 0
    total_worked_minutes: int
    regular_minutes: int
    late_minutes: int
    early_departure_minutes: int
    overtime_day_minutes: int
    overtime_night_minutes: int
    overtime_25_minutes: int = 0
    overtime_50_minutes: int = 0
    overtime_100_minutes: int = 0
    day_type: str = "regular"
    origin_reference: Optional[str] = "Día Regular"
    status: str
    is_manually_corrected: bool
    notes: Optional[str] = None
    employee: Optional[EmployeeOut] = None
    shift: Optional[ShiftOut] = None

    model_config = ConfigDict(from_attributes=True)

class AttendanceCorrectionCreate(BaseModel):
    attendance_processed_id: int
    field_changed: str # e.g. "first_check_in", "last_check_out", "status"
    new_value: str
    reason: str # Justificación obligatoria
