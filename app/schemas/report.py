from pydantic import BaseModel
from typing import Optional, List, Dict, Any
from datetime import date, datetime

class ReportFilter(BaseModel):
    start_date: date
    end_date: date
    employee_id: Optional[int] = None
    department_id: Optional[int] = None
    status: Optional[str] = None
    shift_id: Optional[int] = None

class DailyAttendanceRow(BaseModel):
    date: date
    employee_code: str
    employee_name: str
    department_name: str
    shift_name: str
    check_in: Optional[str] = None
    check_out: Optional[str] = None
    break_duration: Optional[str] = None
    worked_hours: str
    late_minutes: int
    early_departure_minutes: int
    overtime_hours: str
    status: str
    is_corrected: bool
    notes: Optional[str] = None

class MonthlyEmployeeRow(BaseModel):
    date: date
    day_name: str
    shift: str
    entry: Optional[str] = None
    exit: Optional[str] = None
    worked_hours: str
    late_minutes: int
    early_departure_minutes: int
    overtime_hours: str
    status: str
    notes: Optional[str] = None

class DepartmentSummaryRow(BaseModel):
    department_code: str
    department_name: str
    total_employees: int
    total_scheduled_days: int
    present_days: int
    absent_days: int
    late_days: int
    total_worked_hours: float
    total_overtime_hours: float
    attendance_rate_pct: float
