import ipaddress
import logging
from datetime import datetime, timedelta
from typing import Tuple, Optional, List

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import settings
from app.models.device import Device
from app.models.device_command import DeviceCommand
from app.models.attendance_raw import AttendanceRaw
from app.models.sync_history import SyncHistory
from app.services.punch_store import PunchInput, store_punches
from app.utils import get_ecuador_now

logger = logging.getLogger(__name__)

TIME_FORMATS = ("%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S", "%d/%m/%Y %H:%M:%S")


class ADMSRejected(Exception):
    """El equipo no está autorizado para usar el canal ADMS."""


class ZKTecoADMSService:
    @staticmethod
    def ip_allowed(client_ip: str) -> bool:
        nets = [n.strip() for n in (settings.ADMS_ALLOWED_NETWORKS or "").split(",") if n.strip()]
        if not nets:
            return True
        try:
            ip = ipaddress.ip_address(client_ip)
        except ValueError:
            return False
        for n in nets:
            try:
                if ip in ipaddress.ip_network(n, strict=False):
                    return True
            except ValueError:
                continue
        return False

    @staticmethod
    def get_or_create_device_by_sn(db: Session, sn: str, client_ip: str) -> Device:
        """
        Devuelve el equipo registrado con ese número de serie si está habilitado.
        Un SN desconocido se registra como "pendiente" (deshabilitado) para que un administrador
        lo apruebe, salvo que ADMS_AUTO_REGISTER=true. Lanza ADMSRejected si no está autorizado.
        """
        sn = (sn or "").strip()
        if not sn or sn.upper() == "UNKNOWN" or len(sn) > 64:
            raise ADMSRejected("Número de serie ausente o inválido")

        device = db.query(Device).filter(Device.serial_number == sn).first()
        now = get_ecuador_now()
        if not device:
            auto = bool(settings.ADMS_AUTO_REGISTER)
            device = Device(
                name=f"SenseFace 2A ({sn})" if auto else f"Pendiente de aprobar ({sn})",
                ip_address=client_ip,
                port=4370,
                serial_number=sn,
                connection_type="adms",
                status="online" if auto else "pending",
                model="SenseFace 2A",
                is_enabled=auto,
                auto_sync_enabled=auto,
                last_sync_at=now,
                last_error=None if auto else "Equipo nuevo detectado por ADMS: apruébelo en Dispositivos para aceptar sus marcaciones."
            )
            db.add(device)
            db.commit()
            db.refresh(device)
            logger.warning(f"ADMS: equipo nuevo SN={sn} desde {client_ip} registrado {'y habilitado' if auto else 'como PENDIENTE'}.")

        if not device.is_enabled:
            raise ADMSRejected(f"Equipo {sn} no habilitado")

        device.status = "online"
        # Solo los equipos ADMS actualizan su IP: un equipo Pull conserva la IP configurada.
        if device.connection_type == "adms" and client_ip:
            device.ip_address = client_ip
        device.last_sync_at = now
        db.commit()
        return device

    @staticmethod
    def parse_attlog_line(line: str) -> Optional[Tuple[str, datetime, int, int, str]]:
        """
        Interpreta una línea ATTLOG del protocolo PUSH de ZKTeco.
        Formato posicional: PIN \\t FECHA HORA \\t ESTADO \\t VERIFICACIÓN \\t WORKCODE \\t ...
        Formato clave=valor: PIN=1\\tTIME=...\\tSTATUS=0\\tVERIFY=15
        Devuelve (pin, fecha, punch_state, verify_type, workcode) o None si no es válida.
        """
        clean = (line or "").strip()
        if not clean:
            return None
        pin = time_str = None
        state, verify, workcode = 0, 15, "0"

        if "=" in clean:
            delimiter = "\t" if "\t" in clean else ("&" if "&" in clean else " ")
            kv = {}
            for item in clean.split(delimiter):
                if "=" in item:
                    k, v = item.split("=", 1)
                    kv[k.strip().lower()] = v.strip()
            pin = kv.get("pin") or kv.get("user_pin")
            time_str = kv.get("time") or kv.get("checktime")
            if (kv.get("status") or "").isdigit():
                state = int(kv["status"])
            if (kv.get("verify") or "").isdigit():
                verify = int(kv["verify"])
            workcode = kv.get("workcode") or "0"
        else:
            parts = clean.split("\t") if "\t" in clean else clean.split(",")
            if len(parts) < 2:
                return None
            pin, time_str = parts[0].strip(), parts[1].strip()
            if len(parts) > 2 and parts[2].strip().isdigit():
                state = int(parts[2].strip())
            if len(parts) > 3 and parts[3].strip().isdigit():
                verify = int(parts[3].strip())
            if len(parts) > 4 and parts[4].strip():
                workcode = parts[4].strip()

        if not pin or not time_str:
            return None
        for fmt in TIME_FORMATS:
            try:
                return pin, datetime.strptime(time_str, fmt), state, verify, workcode
            except ValueError:
                continue
        logger.warning(f"Formato de fecha inválido en ADMS: {time_str}")
        return None

    @classmethod
    def process_cdata(cls, db: Session, sn: str, table: str, raw_body: str, client_ip: str) -> Tuple[int, str]:
        """Procesa el payload enviado por el SenseFace 2A a /iclock/cdata."""
        device = cls.get_or_create_device_by_sn(db, sn, client_ip)

        if (table or "").upper() != "ATTLOG":
            return 0, "OK"

        lines = [l for l in raw_body.strip().splitlines() if l.strip()]
        if not lines:
            return 0, "OK:0"

        history = SyncHistory(device_id=device.id, started_at=get_ecuador_now(), sync_type="adms", status="running")
        db.add(history)
        db.flush()

        punches = []
        for line in lines:
            parsed = cls.parse_attlog_line(line)
            if parsed:
                pin, ts, state, verify, workcode = parsed
                punches.append(PunchInput(
                    user_pin=pin, timestamp=ts, punch_state=state, verify_type=verify, work_code=workcode,
                    source="push_adms", device_id=device.id, raw_line=line.strip()
                ))

        res = store_punches(db, punches, sync_history_id=history.id)

        history.finished_at = get_ecuador_now()
        history.records_fetched = len(lines)
        history.records_inserted = res.inserted
        history.records_duplicated = res.duplicated
        history.status = "success"
        device.last_sync_at = get_ecuador_now()
        db.commit()

        if res.inserted:
            try:
                from app.services.attendance_engine import AttendanceCalculationEngine
                AttendanceCalculationEngine.calculate_for_punches(db, res.pins_dates)
            except Exception as e:
                logger.warning(f"Aviso al recalcular asistencia tras push ADMS: {e}")

        return res.inserted, f"OK:{res.inserted}"

    @staticmethod
    def pending_commands_for(db: Session, device: Device, limit: int = 10) -> List[DeviceCommand]:
        return db.query(DeviceCommand).filter(
            DeviceCommand.status == "pending",
            (DeviceCommand.device_id == device.id) | (DeviceCommand.serial_number == device.serial_number)
        ).order_by(DeviceCommand.id.asc()).limit(limit).all()

    @staticmethod
    def queue_attlog_query(db: Session, device: Optional[Device] = None) -> int:
        """
        Pide a los equipos ADMS habilitados las marcaciones desde el día anterior a la última
        recibida (no desde una fecha fija). No duplica una consulta que siga pendiente.
        """
        devices = [device] if device else db.query(Device).filter(
            Device.connection_type == "adms", Device.is_enabled == True
        ).all()
        queued = 0
        for d in devices:
            if not d or not d.serial_number:
                continue
            already = db.query(DeviceCommand.id).filter(
                DeviceCommand.status.in_(("pending", "sent")),
                DeviceCommand.command_type == "QUERY_ATTLOG",
                DeviceCommand.serial_number == d.serial_number,
                DeviceCommand.created_at >= datetime.utcnow() - timedelta(hours=1)
            ).first()
            if already:
                continue
            last_ts = db.query(func.max(AttendanceRaw.timestamp)).filter(AttendanceRaw.device_id == d.id).scalar()
            start = (last_ts or get_ecuador_now()) - timedelta(days=1)
            end = get_ecuador_now() + timedelta(minutes=5)
            db.add(DeviceCommand(
                device_id=d.id, serial_number=d.serial_number, command_type="QUERY_ATTLOG",
                command_text=f"DATA QUERY ATTLOG StartTime={start:%Y-%m-%d %H:%M:%S}\tEndTime={end:%Y-%m-%d %H:%M:%S}",
                status="pending"
            ))
            queued += 1
        db.commit()
        return queued
