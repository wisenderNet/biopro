from pydantic import BaseModel, ConfigDict
from typing import Optional, List
from datetime import time, date, datetime

class ShiftBase(BaseModel):
    code: str
    name: str
    shift_type: str = "fixed" # 'fixed', 'night', 'flexible', 'rotative'
    entry_time: time
    exit_time: time
    grace_period_minutes: int = 5
    late_tolerance_minutes: int = 30
    early_departure_tolerance_minutes: int = 5
    has_break: bool = True
    break_start: Optional[time] = None
    break_end: Optional[time] = None
    break_duration_minutes: int = 60
    unmarked_break_penalty_minutes: Optional[int] = None
    is_overnight: bool = False
    expected_work_minutes: int = 480
    generates_overtime: bool = True
    min_minutes_half_day: int = 240
    is_active: bool = True

class ShiftCreate(ShiftBase):
    pass

class ShiftUpdate(BaseModel):
    code: Optional[str] = None
    name: Optional[str] = None
    shift_type: Optional[str] = None
    entry_time: Optional[time] = None
    exit_time: Optional[time] = None
    grace_period_minutes: Optional[int] = None
    late_tolerance_minutes: Optional[int] = None
    early_departure_tolerance_minutes: Optional[int] = None
    has_break: Optional[bool] = None
    break_start: Optional[time] = None
    break_end: Optional[time] = None
    break_duration_minutes: Optional[int] = None
    unmarked_break_penalty_minutes: Optional[int] = None
    is_overnight: Optional[bool] = None
    expected_work_minutes: Optional[int] = None
    generates_overtime: Optional[bool] = None
    min_minutes_half_day: Optional[int] = None
    is_active: Optional[bool] = None

class ShiftOut(ShiftBase):
    id: int
    created_at: datetime
    assigned_count: int = 0

    model_config = ConfigDict(from_attributes=True)

class EmployeeShiftAssign(BaseModel):
    employee_id: int
    shift_id: int
    effective_from: date
    effective_to: Optional[date] = None
    days_of_week: str = "1,2,3,4,5" # 1=Lun ... 7=Dom
    is_active: bool = True
    replace_previous: bool = False # Si es True, desactiva asignaciones previas. Si es False, permite múltiples turnos (rotativo).

class EmployeeShiftBulkAssign(BaseModel):
    employee_ids: List[int]
    shift_id: int
    effective_from: date
    effective_to: Optional[date] = None
    days_of_week: str = "1,2,3,4,5"
    is_active: bool = True
    replace_previous: bool = False # Si es True, cierra las asignaciones previas el día anterior. Si es False, permite turnos rotativos.

class EmployeeShiftOut(BaseModel):
    id: int
    employee_id: int
    shift_id: int
    effective_from: date
    effective_to: Optional[date] = None
    days_of_week: str
    is_active: bool
    shift: ShiftOut

    model_config = ConfigDict(from_attributes=True)
