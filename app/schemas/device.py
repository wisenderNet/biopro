from pydantic import BaseModel, ConfigDict
from typing import Optional, List, Dict, Any
from datetime import datetime

class DeviceBase(BaseModel):
    name: str
    ip_address: str
    port: int = 4370
    comm_key: int = 0
    connection_type: str = "pull" # 'pull', 'adms', 'virtual'
    model: str = "SenseFace 2A"
    auto_sync_enabled: bool = True
    sync_interval_minutes: int = 5
    serial_number: Optional[str] = None
    is_enabled: bool = True

class DeviceCreate(DeviceBase):
    pass

class DeviceUpdate(BaseModel):
    name: Optional[str] = None
    ip_address: Optional[str] = None
    port: Optional[int] = None
    comm_key: Optional[int] = None
    connection_type: Optional[str] = None
    model: Optional[str] = None
    auto_sync_enabled: Optional[bool] = None
    sync_interval_minutes: Optional[int] = None
    serial_number: Optional[str] = None
    is_enabled: Optional[bool] = None

class DeviceOut(DeviceBase):
    id: int
    status: str
    firmware_version: Optional[str] = None
    mac_address: Optional[str] = None
    user_count: int = 0
    finger_count: int = 0
    face_count: int = 0
    record_count: int = 0
    last_sync_at: Optional[datetime] = None
    last_error: Optional[str] = None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)

class DeviceDiagnosticResult(BaseModel):
    device_id: Optional[int] = None
    ip_address: str
    port: int
    ping_ok: bool
    tcp_port_open: bool
    udp_responsive: bool
    zk_protocol_connected: bool
    device_name: Optional[str] = None
    serial_number: Optional[str] = None
    firmware_version: Optional[str] = None
    user_count: Optional[int] = None
    record_count: Optional[int] = None
    latency_ms: Optional[float] = None
    message: str
    error_details: Optional[str] = None
    is_simulated: bool = False

class DeviceSyncResult(BaseModel):
    device_id: int
    started_at: datetime
    finished_at: datetime
    status: str
    records_fetched: int
    records_inserted: int
    records_duplicated: int
    error_message: Optional[str] = None
