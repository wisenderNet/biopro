import logging
from datetime import datetime
from typing import Optional, List, Dict, Any
from sqlalchemy.orm import Session
from app.models.device import Device
from app.models.sync_history import SyncHistory
from app.models.attendance_raw import AttendanceRaw
from app.models.employee import Employee
from app.schemas.device import DeviceSyncResult
from app.utils import get_ecuador_now
from app.services.punch_store import PunchInput, store_punches

logger = logging.getLogger(__name__)

class ZKTecoConnectorService:
    @staticmethod
    def sync_device(db: Session, device_id: int, sync_type: str = "manual") -> DeviceSyncResult:
        """
        Sincroniza marcaciones desde el dispositivo ZKTeco SenseFace 2A vía TCP/IP.
        Realiza deduplicación automática y trazabilidad forense.
        """
        device = db.query(Device).filter(Device.id == device_id).first()
        if not device:
            raise ValueError(f"Dispositivo con ID {device_id} no encontrado")

        started_at = get_ecuador_now()
        history = SyncHistory(
            device_id=device.id,
            started_at=started_at,
            sync_type=sync_type,
            status="running"
        )
        db.add(history)
        db.commit()
        db.refresh(history)

        records_fetched = 0
        records_inserted = 0
        records_duplicated = 0
        error_msg = None

        # Equipos ADMS: las marcaciones llegan por push o desde el repositorio BioAccess
        if device.connection_type == "adms":
            try:
                from app.services.biometric_import_service import BiometricImportService
                from app.services.zkteco_adms import ZKTecoADMSService

                try:
                    ZKTecoADMSService.queue_attlog_query(db, device)
                except Exception as cmd_err:
                    logger.warning(f"Aviso al encolar QUERY_ATTLOG para ADMS: {cmd_err}")

                res = BiometricImportService.sync_from_biometric(db, sync_history_id=history.id)
                records_inserted = res.get("punches_synced", 0)
                records_duplicated = res.get("punches_duplicated", 0)
                records_fetched = records_inserted + records_duplicated

                device.status = "online"
                device.last_sync_at = get_ecuador_now()
                device.last_error = None
                history.status = "success"
            except Exception as e:
                error_msg = f"Error al sincronizar con el biométrico ADMS {device.name}: {str(e)}"
                logger.error(error_msg)
                device.status = "error"
                device.last_error = error_msg
                history.status = "error"
                history.error_message = error_msg

            finished_at = get_ecuador_now()
            history.finished_at = finished_at
            history.records_fetched = records_fetched
            history.records_inserted = records_inserted
            history.records_duplicated = records_duplicated
            db.commit()

            return DeviceSyncResult(
                device_id=device.id, started_at=started_at, finished_at=finished_at, status=history.status,
                records_fetched=records_fetched, records_inserted=records_inserted,
                records_duplicated=records_duplicated, error_message=error_msg
            )

        pins_dates = {}
        conn = None
        try:
            from zk import ZK
            zk = ZK(device.ip_address, port=device.port, timeout=5, password=device.comm_key,
                    force_udp=False, ommit_ping=True)
            try:
                conn = zk.connect()
            except Exception:
                zk = ZK(device.ip_address, port=device.port, timeout=5, password=device.comm_key,
                        force_udp=True, ommit_ping=True)
                conn = zk.connect()

            try:
                conn.disable_device()
                try:
                    conn.set_time(get_ecuador_now())
                except Exception as time_err:
                    logger.warning(f"Aviso al sincronizar hora con {device.name}: {time_err}")
                try:
                    users = conn.get_users()
                    device.user_count = len(users) if users else 0
                except Exception:
                    pass

                attendances = conn.get_attendance() or []
                records_fetched = len(attendances)

                punches = []
                for att in attendances:
                    ts = getattr(att, "timestamp", None)
                    pin = str(getattr(att, "user_id", "") or "").strip()
                    if not ts or not pin:
                        continue
                    state = getattr(att, "punch", 0)
                    verify = getattr(att, "status", 15)
                    punches.append(PunchInput(
                        user_pin=pin, timestamp=ts, punch_state=state, verify_type=verify, source="pull_zkteco",
                        device_id=device.id, raw_line=f"PULL|PIN:{pin}|TIME:{ts}|PUNCH:{state}|VERIFY:{verify}"
                    ))
                res = store_punches(db, punches, sync_history_id=history.id)
                records_inserted, records_duplicated = res.inserted, res.duplicated
                pins_dates = res.pins_dates
            finally:
                try:
                    conn.enable_device()
                except Exception:
                    pass
                try:
                    conn.disconnect()
                except Exception:
                    pass

            device.status = "online"
            device.last_sync_at = get_ecuador_now()
            device.last_error = None
            device.record_count = records_fetched
            history.status = "success"

        except Exception as e:
            db.rollback()
            error_msg = f"Error al sincronizar con {device.ip_address}: {str(e)}"
            logger.error(error_msg)
            device = db.query(Device).filter(Device.id == device_id).first()
            history = db.query(SyncHistory).filter(SyncHistory.id == history.id).first()
            device.status = "error"
            device.last_error = error_msg
            history.status = "error"
            history.error_message = error_msg

        finished_at = get_ecuador_now()
        history.finished_at = finished_at
        history.records_fetched = records_fetched
        history.records_inserted = records_inserted
        history.records_duplicated = records_duplicated
        db.commit()

        if pins_dates:
            try:
                from app.services.attendance_engine import AttendanceCalculationEngine
                AttendanceCalculationEngine.calculate_for_punches(db, pins_dates)
            except Exception as e:
                logger.warning(f"Aviso al recalcular tras sincronización Pull: {e}")

        return DeviceSyncResult(
            device_id=device.id, started_at=started_at, finished_at=finished_at, status=history.status,
            records_fetched=records_fetched, records_inserted=records_inserted,
            records_duplicated=records_duplicated, error_message=error_msg
        )

    @staticmethod
    def simulate_test_punches(db: Session, device_id: int, punches_data: List[Dict[str, Any]]) -> DeviceSyncResult:
        """
        Genera marcaciones de prueba controladas para validación y tests automatizados.
        """
        device = db.query(Device).filter(Device.id == device_id).first()
        started_at = get_ecuador_now()
        
        history = SyncHistory(
            device_id=device_id,
            started_at=started_at,
            sync_type="simulation",
            status="running"
        )
        db.add(history)
        db.commit()
        db.refresh(history)

        employees_map = {
            emp.biometric_pin: emp.id 
            for emp in db.query(Employee).filter(Employee.is_active == True).all()
        }

        existing_punches = set()
        if punches_data:
            p_times = [p["timestamp"] if isinstance(p["timestamp"], datetime) else datetime.fromisoformat(p["timestamp"]) for p in punches_data]
            p_pins = [str(p["user_pin"]).strip() for p in punches_data if "user_pin" in p]
            if p_times and p_pins:
                existing_punches = {
                    (raw.user_pin, raw.timestamp.strftime("%Y-%m-%d %H:%M:%S"), raw.punch_state)
                    for raw in db.query(AttendanceRaw.user_pin, AttendanceRaw.timestamp, AttendanceRaw.punch_state).filter(
                        AttendanceRaw.user_pin.in_(p_pins),
                        AttendanceRaw.timestamp >= min(p_times),
                        AttendanceRaw.timestamp <= max(p_times)
                    ).all()
                }

        records_inserted = 0
        records_duplicated = 0

        for p in punches_data:
            user_pin = str(p["user_pin"]).strip()
            ts = p["timestamp"] if isinstance(p["timestamp"], datetime) else datetime.fromisoformat(p["timestamp"])
            state = p.get("punch_state", 0)
            verify = p.get("verify_type", 15)

            punch_key = (user_pin, ts.strftime("%Y-%m-%d %H:%M:%S"), state)
            if punch_key in existing_punches:
                records_duplicated += 1
                continue

            emp_id = employees_map.get(user_pin)
            raw = AttendanceRaw(
                device_id=device_id,
                user_pin=user_pin,
                employee_id=emp_id,
                timestamp=ts,
                punch_state=state,
                verify_type=verify,
                source="simulation",
                raw_line=f"SIM|PIN:{user_pin}|TIME:{ts}|STATE:{state}",
                sync_history_id=history.id
            )
            db.add(raw)
            existing_punches.add(punch_key)
            records_inserted += 1

        finished_at = get_ecuador_now()
        history.finished_at = finished_at
        history.status = "success"
        history.records_fetched = len(punches_data)
        history.records_inserted = records_inserted
        history.records_duplicated = records_duplicated

        if device:
            device.last_sync_at = finished_at
            device.status = "online"
            device.last_error = None

        db.commit()

        return DeviceSyncResult(
            device_id=device_id,
            started_at=started_at,
            finished_at=finished_at,
            status="success",
            records_fetched=len(punches_data),
            records_inserted=records_inserted,
            records_duplicated=records_duplicated,
            error_message=None
        )
