from datetime import datetime
import logging

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.device_command import DeviceCommand
from app.services.zkteco_adms import ZKTecoADMSService, ADMSRejected

logger = logging.getLogger(__name__)

router = APIRouter(tags=["ADMS Push ZKTeco"])

MAX_BODY_BYTES = 2 * 1024 * 1024  # 2 MB por envío


def get_param(request: Request, *names: str, default: str = "") -> str:
    """Extrae un parámetro de consulta sin importar mayúsculas/minúsculas."""
    wanted = [n.lower() for n in names]
    for key, val in request.query_params.items():
        if key.lower() in wanted:
            return val
    return default


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else ""


def _reject(reason: str, sn: str, ip: str) -> Response:
    logger.warning(f"ADMS rechazado (SN={sn or '-'}, IP={ip or '-'}): {reason}")
    # Un código distinto de 200 hace que el equipo conserve sus marcaciones y reintente más tarde
    return Response(content="UNAUTHORIZED", status_code=403, media_type="text/plain")


def _authorize(request: Request, db: Session):
    sn = get_param(request, "SN")
    ip = _client_ip(request)
    if not ZKTecoADMSService.ip_allowed(ip):
        return None, _reject("IP fuera de las redes permitidas", sn, ip)
    try:
        return ZKTecoADMSService.get_or_create_device_by_sn(db, sn, ip), None
    except ADMSRejected as e:
        return None, _reject(str(e), sn, ip)


@router.get("/iclock/cdata")
def adms_get_cdata(request: Request, db: Session = Depends(get_db)):
    """Handshake de inicialización y opciones ADMS."""
    device, rejected = _authorize(request, db)
    if rejected:
        return rejected
    sn = device.serial_number
    config_response = (
        f"GET OPTION FROM: {sn}\n"
        "Stamp=9999\n"
        "OpStamp=9999\n"
        "PhotoStamp=0\n"
        "TransFlag=1111111111\n"
        "ErrorDelay=60\n"
        "Delay=10\n"
        "TransTimes=00:00;14:00\n"
        "TransInterval=1\n"
        "TransTables=User Transaction\n"
        "Realtime=1\n"
        "TimeZone=-5\n"
        "ServerVersion=3.1.1\n"
    )
    return Response(content=config_response, media_type="text/plain")


@router.post("/iclock/cdata")
async def adms_post_cdata(request: Request, db: Session = Depends(get_db)):
    """Recepción en tiempo real de marcaciones del SenseFace 2A."""
    device, rejected = _authorize(request, db)
    if rejected:
        return rejected
    table = get_param(request, "table", default="ATTLOG")
    raw_body = await request.body()
    if len(raw_body) > MAX_BODY_BYTES:
        return Response(content="PAYLOAD TOO LARGE", status_code=413, media_type="text/plain")
    body_text = raw_body.decode("utf-8", errors="ignore")
    count, reply = ZKTecoADMSService.process_cdata(
        db, sn=device.serial_number, table=table, raw_body=body_text, client_ip=_client_ip(request))
    logger.info(f"ADMS {device.serial_number}: tabla {table}, {count} marcaciones nuevas.")
    return Response(content=reply, media_type="text/plain")


@router.get("/iclock/getrequest")
def adms_get_request(request: Request, db: Session = Depends(get_db)):
    """Heartbeat del equipo: entrega solo los comandos pendientes de ESE equipo."""
    device, rejected = _authorize(request, db)
    if rejected:
        return rejected

    pending = ZKTecoADMSService.pending_commands_for(db, device)
    if not pending:
        return Response(content="OK", media_type="text/plain")

    lines = []
    for cmd in pending:
        cmd.status = "sent"
        cmd.sent_at = datetime.utcnow()
        lines.append(f"C:{cmd.id}:{cmd.command_text}")
    db.commit()
    logger.info(f"Enviando {len(pending)} comandos al equipo {device.serial_number}.")
    return Response(content="\n".join(lines) + "\n", media_type="text/plain")


@router.post("/iclock/registry")
def adms_registry(request: Request, db: Session = Depends(get_db)):
    device, rejected = _authorize(request, db)
    if rejected:
        return rejected
    return Response(content="RegistryCode=1\nRegistry=OK", media_type="text/plain")


@router.post("/iclock/devicecmd")
async def adms_device_cmd(request: Request, db: Session = Depends(get_db)):
    """Confirmación de ejecución de comandos (solo de comandos de este mismo equipo)."""
    device, rejected = _authorize(request, db)
    if rejected:
        return rejected
    body_text = (await request.body()).decode("utf-8", errors="ignore")

    for line in body_text.strip().splitlines():
        parts = dict(item.split("=", 1) for item in line.split("&") if "=" in item)
        cmd_id_str = parts.get("ID", "")
        ret_code = parts.get("Return", "0")
        if not cmd_id_str.isdigit():
            continue
        cmd = db.query(DeviceCommand).filter(
            DeviceCommand.id == int(cmd_id_str),
            (DeviceCommand.device_id == device.id) | (DeviceCommand.serial_number == device.serial_number)
        ).first()
        if cmd:
            cmd.status = "executed" if ret_code == "0" else "failed"
            cmd.response_code = int(ret_code) if ret_code.lstrip("-").isdigit() else -1
            cmd.response_content = line[:1000]
            cmd.executed_at = datetime.utcnow()
    db.commit()
    return Response(content="OK", media_type="text/plain")


@router.get("/iclock/ping")
def adms_ping():
    return Response(content="OK", media_type="text/plain")


@router.post("/iclock/fdata")
def adms_fdata(request: Request, db: Session = Depends(get_db)):
    device, rejected = _authorize(request, db)
    if rejected:
        return rejected
    return Response(content="OK", media_type="text/plain")
