from pydantic import BaseModel, ConfigDict
from typing import Optional
from datetime import date, datetime

class HolidayBase(BaseModel):
    name: str
    date: date
    is_recurring: bool = False

class HolidayCreate(HolidayBase):
    pass

class HolidayUpdate(BaseModel):
    name: Optional[str] = None
    date: Optional[date] = None
    is_recurring: Optional[bool] = None

class HolidayOut(HolidayBase):
    id: int
    created_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)
