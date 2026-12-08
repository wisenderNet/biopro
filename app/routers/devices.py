from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from typing import List, Optional
from app.database import get_db
from app.models.device import Device
from app.models.audit import AuditLog
from app.schemas.device import DeviceCreate, DeviceUpdate, DeviceOut, DeviceDiagnosticResult, DeviceSyncResult
from app.services.zkteco_diagnostic import ZKTecoDiagnosticService
from app.services.zkteco_connector import ZKTecoConnectorService
from app.services.auth_service import AuthService

router = APIRouter(prefix="/api/devices", tags=["Dispositivos Biométricos"])


def _validate_private_ip(ip: str) -> None:
    """Las herramientas de diagnóstico solo se permiten contra redes locales privadas."""
    import ipaddress
    try:
        addr = ipaddress.ip_address(ip.strip())
    except ValueError:
        raise HTTPException(status_code=400, detail="Dirección IP no válida.")
    if not addr.is_private or addr.is_loopback or addr.is_link_local:
        raise HTTPException(status_code=400, detail="Solo se permiten IPs de la red local privada.")

@router.get("", response_model=List[DeviceOut])
def list_devices(db: Session = Depends(get_db), user=Depends(AuthService.require_module("devices"))):
    return db.query(Device).order_by(Device.id.asc()).all()

@router.post("", response_model=DeviceOut)
def create_device(data: DeviceCreate, db: Session = Depends(get_db), user=Depends(AuthService.require_module_write("devices"))):
    existing = db.query(Device).filter(Device.ip_address == data.ip_address).first()
    if existing:
        raise HTTPException(status_code=400, detail=f"Ya existe un dispositivo registrado con la IP {data.ip_address}")
    if data.connection_type not in ("pull", "adms", "virtual"):
        raise HTTPException(status_code=400, detail="Tipo de conexión no válido (pull, adms o virtual).")
    sn = (data.serial_number or "").strip() or None
    if sn and db.query(Device).filter(Device.serial_number == sn).first():
        raise HTTPException(status_code=400, detail=f"Ya existe un dispositivo con el número de serie {sn}")
    payload = data.model_dump()
    payload["serial_number"] = sn
    device = Device(**payload)
    db.add(device)
    db.commit()
    db.refresh(device)

    db.add(AuditLog(
        user_id=user.id,
        action="CREATE",
        entity="device",
        entity_id=str(device.id),
        details=f"Dispositivo registrado: {device.name} ({device.ip_address}:{device.port})"
    ))
    db.commit()
    return device

@router.get("/bioaccess-commands")
def get_bioaccess_command_results(pin: Optional[str] = None, limit: int = Query(30, ge=1, le=200),
                                  db: Session = Depends(get_db), user=Depends(AuthService.require_module("employees"))):
    """Órdenes enviadas al biométrico por BioAccess y la respuesta del equipo (para revisar bajas)."""
    from app.services.two_way_sync import TwoWaySyncService
    return TwoWaySyncService.device_command_results(pin, limit)


@router.get("/{device_id}", response_model=DeviceOut)
def get_device(device_id: int, db: Session = Depends(get_db), user=Depends(AuthService.require_module("devices"))):
    device = db.query(Device).filter(Device.id == device_id).first()
    if not device:
        raise HTTPException(status_code=404, detail="Dispositivo no encontrado")
    return device

@router.put("/{device_id}", response_model=DeviceOut)
def update_device(device_id: int, data: DeviceUpdate, db: Session = Depends(get_db), user=Depends(AuthService.require_module_write("devices"))):
    device = db.query(Device).filter(Device.id == device_id).first()
    if not device:
        raise HTTPException(status_code=404, detail="Dispositivo no encontrado")

    changes = data.model_dump(exclude_unset=True)
    if "connection_type" in changes and changes["connection_type"] not in ("pull", "adms", "virtual"):
        raise HTTPException(status_code=400, detail="Tipo de conexión no válido (pull, adms o virtual).")
    if "serial_number" in changes:
        sn = (changes["serial_number"] or "").strip() or None
        if sn and db.query(Device).filter(Device.serial_number == sn, Device.id != device.id).first():
            raise HTTPException(status_code=400, detail=f"Ya existe otro dispositivo con el número de serie {sn}")
        changes["serial_number"] = sn
    for k, v in changes.items():
        setattr(device, k, v)
    if changes.get("is_enabled") is True and device.status == "pending":
        device.status = "offline"
        device.last_error = None
        if device.name.startswith("Pendiente de aprobar"):
            device.name = f"SenseFace 2A ({device.serial_number})"
    
    db.add(AuditLog(
        user_id=user.id,
        action="UPDATE",
        entity="device",
        entity_id=str(device.id),
        details=f"Dispositivo actualizado: {device.name}"
    ))
    db.commit()
    db.refresh(device)
    return device

@router.delete("/{device_id}")
def delete_device(device_id: int, db: Session = Depends(get_db), user=Depends(AuthService.require_role(["admin"]))):
    device = db.query(Device).filter(Device.id == device_id).first()
    if not device:
        raise HTTPException(status_code=404, detail="Dispositivo no encontrado")
    
    db.add(AuditLog(
        user_id=user.id,
        action="DELETE",
        entity="device",
        entity_id=str(device.id),
        details=f"Dispositivo eliminado: {device.name} ({device.ip_address})"
    ))
    db.delete(device)
    db.commit()
    return {"message": "Dispositivo eliminado exitosamente"}

@router.post("/{device_id}/diagnose", response_model=DeviceDiagnosticResult)
def diagnose_device(device_id: int, db: Session = Depends(get_db), user=Depends(AuthService.require_module("devices"))):
    device = db.query(Device).filter(Device.id == device_id).first()
    if not device:
        raise HTTPException(status_code=404, detail="Dispositivo no encontrado")
    
    if device.connection_type == "adms":
        import time as _time
        from datetime import datetime as _dt, timedelta as _td
        from app.utils import get_ecuador_now
        t0 = _time.time()
        ping_ok = ZKTecoDiagnosticService.ping_host(device.ip_address)
        latency = round((_time.time() - t0) * 1000, 1) if ping_ok else None
        recent = bool(device.last_sync_at and device.last_sync_at >= get_ecuador_now() - _td(minutes=5))
        if recent:
            msg = (f"El equipo {device.name} envió su último heartbeat ADMS a las "
                   f"{device.last_sync_at:%H:%M:%S}. Canal Push operativo.")
        elif ping_ok:
            msg = (f"El equipo responde a ping, pero no envía heartbeat ADMS desde "
                   f"{device.last_sync_at:%Y-%m-%d %H:%M}" if device.last_sync_at else
                   "El equipo responde a ping, pero nunca ha enviado heartbeat ADMS a este servidor.")
        else:
            msg = f"Sin respuesta de red (ping) desde {device.ip_address} y sin heartbeat ADMS reciente."
        if not device.is_enabled:
            msg += " El equipo está pendiente de aprobación: habilítelo para aceptar sus marcaciones."
        diag = DeviceDiagnosticResult(
            device_id=device.id, ip_address=device.ip_address, port=device.port,
            ping_ok=ping_ok, tcp_port_open=False, udp_responsive=False, zk_protocol_connected=recent,
            device_name=device.model, serial_number=device.serial_number, firmware_version=device.firmware_version,
            user_count=device.user_count, record_count=device.record_count, latency_ms=latency,
            message=msg, error_details=None if recent else "Sin heartbeat ADMS en los últimos 5 minutos",
            is_simulated=False
        )
        device.status = "online" if recent else ("pending" if not device.is_enabled else "offline")
        device.last_error = None if recent else msg
    else:
        diag = ZKTecoDiagnosticService.diagnose_device(
            ip=device.ip_address,
            port=device.port,
            comm_key=device.comm_key
        )
        diag.device_id = device.id

        # Actualizar estado del dispositivo en base de datos
        if diag.zk_protocol_connected:
            device.status = "online"
            device.last_error = None
            if diag.device_name: device.model = diag.device_name
            if diag.serial_number: device.serial_number = diag.serial_number
            if diag.firmware_version: device.firmware_version = diag.firmware_version
            if diag.user_count is not None: device.user_count = diag.user_count
            if diag.record_count is not None: device.record_count = diag.record_count
        elif diag.ping_ok:
            device.status = "error"
            device.last_error = diag.message
        else:
            device.status = "offline"
            device.last_error = diag.message

    db.commit()
    return diag

@router.post("/{device_id}/sync", response_model=DeviceSyncResult)
def sync_device_now(device_id: int, db: Session = Depends(get_db), user=Depends(AuthService.require_module_write("devices"))):
    device = db.query(Device).filter(Device.id == device_id).first()
    if not device:
        raise HTTPException(status_code=404, detail="Dispositivo no encontrado")
    
    res = ZKTecoConnectorService.sync_device(db, device_id=device.id, sync_type="manual")
    if res.status == "error":
        raise HTTPException(status_code=400, detail=res.error_message)
    return res

@router.post("/test-ip", response_model=DeviceDiagnosticResult)
def test_arbitrary_ip(
    ip: str = Query(..., description="Dirección IP a probar"),
    port: int = Query(4370),
    comm_key: int = Query(0),
    user=Depends(AuthService.require_module_write("devices"))
):
    _validate_private_ip(ip)
    return ZKTecoDiagnosticService.diagnose_device(ip=ip, port=port, comm_key=comm_key)

@router.get("/scan-lan")
def scan_local_lan(
    subnet: str = Query("192.168.102", description="Prefijo de la subred ej. 192.168.102"),
    user=Depends(AuthService.require_module_write("devices"))
):
    """Escanea la subred en busca de dispositivos ZKTeco con puerto 4370 abierto."""
    parts = subnet.strip().split(".")
    if len(parts) != 3 or not all(p.isdigit() and 0 <= int(p) <= 255 for p in parts):
        raise HTTPException(status_code=400, detail="Subred no válida. Use el formato 192.168.102")
    _validate_private_ip(f"{subnet.strip()}.1")
    return ZKTecoDiagnosticService.scan_subnet(subnet_prefix=subnet, port=4370)
