import json
import os
import subprocess
import tempfile
import time as time_mod
import logging
from datetime import datetime, date, time
from zoneinfo import ZoneInfo
from typing import Dict, Any, Tuple, Optional
from urllib.parse import urlparse
from sqlalchemy.orm import Session
import httpx
import boto3
from botocore.exceptions import ClientError, BotoCoreError

from app.config import settings
from app.version import __version__
from app.models.department import Department
from app.models.employee import Employee
from app.models.device import Device
from app.models.shift import Shift, EmployeeShift
from app.models.attendance_raw import AttendanceRaw
from app.models.attendance_record import AttendanceProcessed
from app.models.leave import Leave
from app.models.holiday import Holiday
from app.models.audit import AuditLog
from app.models.system_setting import SystemSetting

logger = logging.getLogger(__name__)
TZ_ECUADOR = ZoneInfo("America/Guayaquil")

class BackupService:
    @staticmethod
    def get_settings(db: Session, mask_secrets: bool = True) -> Dict[str, Any]:
        """Recupera la configuración de respaldos, S3 y Webhook."""
        defaults = {
            "backup_enabled": "true",
            "backup_schedule_time": "21:00",
            "backup_s3_enabled": "false",
            "backup_s3_bucket": "",
            "backup_s3_region": "us-east-1",
            "backup_s3_endpoint_url": "",
            "backup_s3_access_key": "",
            "backup_s3_secret_key": "",
            "backup_s3_prefix": "backups/",
            "backup_webhook_url": ""
        }

        stored_settings = db.query(SystemSetting).filter(
            SystemSetting.key.like("backup_%")
        ).all()
        config = defaults.copy()
        for s in stored_settings:
            config[s.key] = s.value or ""

        from app.services.secret_box import decrypt
        secret = decrypt(config.get("backup_s3_secret_key", ""))
        has_secret = bool(secret and secret.strip())
        
        result = {
            "enabled": config.get("backup_enabled") == "true",
            "schedule_time": config.get("backup_schedule_time", "21:00"),
            "s3_enabled": config.get("backup_s3_enabled") == "true",
            "s3_bucket": config.get("backup_s3_bucket", ""),
            "s3_region": config.get("backup_s3_region", "us-east-1"),
            "s3_endpoint_url": config.get("backup_s3_endpoint_url", ""),
            "s3_access_key": config.get("backup_s3_access_key", ""),
            "s3_prefix": config.get("backup_s3_prefix", "backups/"),
            "webhook_url": config.get("backup_webhook_url", ""),
            "has_secret": has_secret
        }

        if mask_secrets:
            result["s3_secret_key"] = "••••••••••••••••" if has_secret else ""
        else:
            result["s3_secret_key"] = secret

        return result

    @staticmethod
    def save_settings(db: Session, new_settings: Dict[str, Any]) -> Dict[str, Any]:
        """Guarda la configuración y actualiza la alarma de ejecución diaria."""
        key_mapping = {
            "enabled": "backup_enabled",
            "schedule_time": "backup_schedule_time",
            "s3_enabled": "backup_s3_enabled",
            "s3_bucket": "backup_s3_bucket",
            "s3_region": "backup_s3_region",
            "s3_endpoint_url": "backup_s3_endpoint_url",
            "s3_access_key": "backup_s3_access_key",
            "s3_secret_key": "backup_s3_secret_key",
            "s3_prefix": "backup_s3_prefix",
            "webhook_url": "backup_webhook_url"
        }

        for input_key, setting_key in key_mapping.items():
            if input_key in new_settings:
                val = new_settings[input_key]
                if isinstance(val, bool):
                    val_str = "true" if val else "false"
                else:
                    val_str = str(val or "").strip()

                if input_key == "s3_secret_key":
                    if "••••" in val_str or not val_str:
                        continue
                    from app.services.secret_box import encrypt
                    val_str = encrypt(val_str)
                if input_key == "schedule_time":
                    try:
                        hh, mm = [int(x) for x in val_str.split(":")]
                        assert 0 <= hh <= 23 and 0 <= mm <= 59
                        val_str = f"{hh:02d}:{mm:02d}"
                    except Exception:
                        raise ValueError("Hora de respaldo no válida. Use HH:MM (24 horas).")

                setting = db.query(SystemSetting).filter(SystemSetting.key == setting_key).first()
                if not setting:
                    setting = SystemSetting(key=setting_key, value=val_str)
                    db.add(setting)
                else:
                    setting.value = val_str

        db.commit()

        # Reprogramar la tarea en APScheduler dinámicamente
        time_str = new_settings.get("schedule_time") or BackupService.get_settings(db).get("schedule_time", "21:00")
        try:
            hour, minute = [int(p) for p in time_str.split(":")]
            from app.services.sync_scheduler import reschedule_backup_job
            reschedule_backup_job(hour, minute)
            logger.info(f"Programador de respaldo reprogramado exitosamente a las {hour:02d}:{minute:02d}")
        except Exception as e:
            logger.warning(f"Aviso al reprogramar job de respaldo: {e}")

        return BackupService.get_settings(db, mask_secrets=True)

    @staticmethod
    def backup_dir() -> str:
        path = settings.BACKUP_DIR
        os.makedirs(path, exist_ok=True)
        return path

    @staticmethod
    def list_backup_files() -> list:
        try:
            path = BackupService.backup_dir()
        except OSError:
            return []
        files = []
        for name in sorted(os.listdir(path), reverse=True):
            if not name.endswith(".backup"):
                continue
            full = os.path.join(path, name)
            st = os.stat(full)
            files.append({
                "filename": name,
                "size_mb": round(st.st_size / (1024 * 1024), 2),
                "created_at": datetime.fromtimestamp(st.st_mtime, TZ_ECUADOR).strftime("%Y-%m-%d %H:%M:%S"),
            })
        return files

    @staticmethod
    def resolve_backup_file(filename: str) -> str:
        """Devuelve la ruta de un respaldo guardado, impidiendo rutas fuera del directorio."""
        name = os.path.basename(filename or "")
        if not name.endswith(".backup") or name != filename:
            raise FileNotFoundError("Nombre de respaldo no válido")
        full = os.path.join(BackupService.backup_dir(), name)
        if not os.path.isfile(full):
            raise FileNotFoundError("Respaldo no encontrado")
        return full

    @staticmethod
    def apply_retention() -> int:
        """Conserva los últimos N respaldos diarios y el primero de cada uno de los últimos M meses."""
        files = BackupService.list_backup_files()
        keep = set(f["filename"] for f in files[:max(1, settings.BACKUP_RETENTION_DAILY)])
        months = {}
        for f in sorted(files, key=lambda x: x["filename"]):
            month = f["created_at"][:7]
            months.setdefault(month, f["filename"])
        for month in sorted(months.keys(), reverse=True)[:max(0, settings.BACKUP_RETENTION_MONTHLY)]:
            keep.add(months[month])
        removed = 0
        for f in files:
            if f["filename"] not in keep:
                try:
                    os.remove(os.path.join(BackupService.backup_dir(), f["filename"]))
                    removed += 1
                except OSError:
                    pass
        return removed

    @staticmethod
    def create_pg_dump_backup() -> Tuple[str, str, int]:
        """
        Ejecuta pg_dump en formato Custom Archive (.backup) y lo guarda en el directorio
        persistente de respaldos (volumen ./data/backups). Retorna (ruta, nombre, tamaño).
        """
        parsed = urlparse(os.getenv("DATABASE_URL", settings.DATABASE_URL))
        timestamp_str = datetime.now(TZ_ECUADOR).strftime("%Y%m%d_%H%M%S")
        filename = f"biometrico_db_{timestamp_str}.backup"
        filepath = os.path.join(BackupService.backup_dir(), filename)

        env = os.environ.copy()
        if parsed.password:
            env["PGPASSWORD"] = parsed.password

        cmd = [
            "pg_dump",
            "-h", parsed.hostname or "db",
            "-p", str(parsed.port or 5432),
            "-U", parsed.username or "bio_user",
            "-d", parsed.path.lstrip("/") or "biometrico_db",
            "-Fc",
            f"--file={filepath}"
        ]

        logger.info(f"Iniciando pg_dump para {filename}...")
        start_t = time_mod.time()
        res = subprocess.run(cmd, env=env, capture_output=True, text=True)
        duration = round(time_mod.time() - start_t, 2)

        if res.returncode != 0:
            err_msg = res.stderr or "Error desconocido al ejecutar pg_dump"
            logger.error(f"Fallo en pg_dump: {err_msg}")
            raise RuntimeError(f"Fallo al generar .backup de PostgreSQL: {err_msg}")

        if not os.path.exists(filepath):
            raise FileNotFoundError(f"No se encontró el archivo generado: {filepath}")

        size_bytes = os.path.getsize(filepath)
        logger.info(f"pg_dump completado exitosamente en {duration}s: {filename} ({size_bytes} bytes)")
        return filepath, filename, size_bytes

    @staticmethod
    def upload_to_s3(filepath: str, filename: str, config: Dict[str, Any]) -> Dict[str, Any]:
        """Sube el archivo .backup a Amazon S3 o servicio compatible S3."""
        bucket = (config.get("s3_bucket") or "").strip()
        if not bucket:
            raise ValueError("El nombre del Bucket de S3 no está configurado.")

        access_key = (config.get("s3_access_key") or "").strip()
        secret_key = (config.get("s3_secret_key") or "").strip()
        region = (config.get("s3_region") or "us-east-1").strip()
        raw_endpoint = (config.get("s3_endpoint_url") or "").strip()
        if raw_endpoint and not raw_endpoint.startswith("http://") and not raw_endpoint.startswith("https://"):
            endpoint_url = f"https://{raw_endpoint}"
        else:
            endpoint_url = raw_endpoint or None
        prefix = (config.get("s3_prefix") or "backups/").strip("/ ")

        now = datetime.now(TZ_ECUADOR)
        date_folder = now.strftime("%Y/%m")
        key = f"{prefix}/{date_folder}/{filename}" if prefix else f"{date_folder}/{filename}"

        session = boto3.session.Session()
        s3_kwargs = {
            "region_name": region
        }
        if access_key and secret_key:
            s3_kwargs["aws_access_key_id"] = access_key
            s3_kwargs["aws_secret_access_key"] = secret_key
        if endpoint_url:
            s3_kwargs["endpoint_url"] = endpoint_url

        s3 = session.client("s3", **s3_kwargs)

        logger.info(f"Subiendo {filename} a S3: s3://{bucket}/{key}...")
        start_t = time_mod.time()
        s3.upload_file(
            Filename=filepath,
            Bucket=bucket,
            Key=key,
            ExtraArgs={"ContentType": "application/octet-stream"}
        )
        duration = round(time_mod.time() - start_t, 2)
        s3_uri = f"s3://{bucket}/{key}"
        logger.info(f"Subida a S3 exitosa en {duration}s: {s3_uri}")

        return {
            "status": "success",
            "bucket": bucket,
            "key": key,
            "s3_uri": s3_uri,
            "duration_seconds": duration
        }

    @staticmethod
    def test_s3_connection(config: Dict[str, Any]) -> Dict[str, Any]:
        """Verifica la conectividad y existencia del Bucket S3 con las credenciales dadas."""
        bucket = (config.get("s3_bucket") or "").strip()
        if not bucket:
            return {"status": "error", "message": "El nombre del Bucket S3 es obligatorio."}

        access_key = (config.get("s3_access_key") or "").strip()
        secret_key = (config.get("s3_secret_key") or "").strip()
        region = (config.get("s3_region") or "us-east-1").strip()
        raw_endpoint = (config.get("s3_endpoint_url") or "").strip()
        if raw_endpoint and not raw_endpoint.startswith("http://") and not raw_endpoint.startswith("https://"):
            endpoint_url = f"https://{raw_endpoint}"
        else:
            endpoint_url = raw_endpoint or None

        session = boto3.session.Session()
        s3_kwargs = {"region_name": region}
        if access_key and secret_key:
            s3_kwargs["aws_access_key_id"] = access_key
            s3_kwargs["aws_secret_access_key"] = secret_key
        if endpoint_url:
            s3_kwargs["endpoint_url"] = endpoint_url

        try:
            s3 = session.client("s3", **s3_kwargs)
            s3.head_bucket(Bucket=bucket)
            return {
                "status": "success",
                "message": f"Conexión exitosa a Amazon S3. El bucket '{bucket}' existe y es accesible con estas credenciales."
            }
        except ClientError as e:
            code = e.response.get("Error", {}).get("Code", "Error")
            msg = e.response.get("Error", {}).get("Message", str(e))
            return {"status": "error", "message": f"Fallo de AWS S3 [{code}]: {msg}"}
        except Exception as e:
            return {"status": "error", "message": f"Error al conectar con S3: {str(e)}"}

    @staticmethod
    def send_webhook_notification(webhook_url: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Envía notificación HTTP POST al Webhook configurado."""
        if not webhook_url or not webhook_url.strip():
            return {"status": "skipped", "message": "Webhook no configurado"}

        url = webhook_url.strip()
        try:
            logger.info(f"Enviando notificación Webhook a {url}...")
            with httpx.Client(timeout=15.0) as client:
                res = client.post(url, json=payload)
                return {
                    "status": "success" if res.is_success else "warning",
                    "http_code": res.status_code,
                    "response_text": res.text[:200]
                }
        except Exception as e:
            logger.warning(f"Error al notificar al Webhook: {e}")
            return {"status": "error", "message": str(e)}

    @staticmethod
    def run_full_backup_pipeline(db: Session, trigger_source: str = "manual", current_user_id: Optional[int] = None) -> Dict[str, Any]:
        """
        Orquesta el flujo completo de respaldo:
        1. Volcado .backup de PostgreSQL.
        2. Subida a S3 si está habilitada.
        3. Notificación al Webhook configurado.
        4. Registro en auditoría.
        5. Limpieza de archivos temporales.
        """
        cfg = BackupService.get_settings(db, mask_secrets=False)
        start_time = time_mod.time()
        filepath = None
        s3_res = None
        webhook_res = None
        overall_status = "success"
        error_details = None

        try:
            # 1. Crear .backup
            filepath, filename, size_bytes = BackupService.create_pg_dump_backup()
            size_mb = round(size_bytes / (1024 * 1024), 2)

            # 2. Subir a S3 si está activado
            if cfg.get("s3_enabled") and cfg.get("s3_bucket"):
                try:
                    s3_res = BackupService.upload_to_s3(filepath, filename, cfg)
                except Exception as s3_err:
                    logger.error(f"Error al subir a S3: {s3_err}")
                    overall_status = "warning"
                    error_details = f"Fallo al subir a S3: {str(s3_err)}"

            total_duration = round(time_mod.time() - start_time, 2)

            # 3. Preparar y disparar Webhook
            webhook_payload = {
                "event": "database_backup_completed",
                "status": overall_status,
                "system": "BioControl ZKTeco SenseFace 2A",
                "filename": filename,
                "file_size_mb": size_mb,
                "file_size_bytes": size_bytes,
                "format": "PostgreSQL Custom Archive (.backup)",
                "trigger": trigger_source,
                "s3_uploaded": bool(s3_res and s3_res.get("status") == "success"),
                "s3_uri": s3_res.get("s3_uri") if s3_res else None,
                "s3_bucket": cfg.get("s3_bucket") if cfg.get("s3_enabled") else None,
                "duration_seconds": total_duration,
                "completed_at": datetime.now(TZ_ECUADOR).strftime("%Y-%m-%d %H:%M:%S"),
                "error": error_details
            }

            if cfg.get("webhook_url"):
                webhook_res = BackupService.send_webhook_notification(cfg["webhook_url"], webhook_payload)

            # 4. Registrar en Auditoría
            audit_msg = (
                f"Respaldo PostgreSQL .backup guardado en {settings.BACKUP_DIR}/{filename} ({size_mb} MB). "
                f"Trigger: {trigger_source}. "
                f"S3: {s3_res.get('s3_uri') if s3_res else 'No activo/omitido'}. "
                f"Webhook: {webhook_res.get('status') if webhook_res else 'No configurado'}."
            )
            audit = AuditLog(
                user_id=current_user_id,
                action="BACKUP",
                entity="database_pg",
                details=audit_msg
            )
            db.add(audit)
            db.commit()

            return {
                "status": overall_status,
                "filename": filename,
                "size_mb": size_mb,
                "size_bytes": size_bytes,
                "duration_seconds": total_duration,
                "s3": s3_res,
                "webhook": webhook_res,
                "stored_path": filepath,
                "message": (f"Respaldo guardado en {settings.BACKUP_DIR}/{filename}"
                            + (" y subido a S3." if s3_res else ".")) if overall_status == "success"
                           else f"Respaldo guardado localmente pero con avisos: {error_details}"
            }

        except Exception as e:
            total_duration = round(time_mod.time() - start_time, 2)
            logger.error(f"Error crítico en pipeline de respaldo: {e}")
            
            # Notificar fallo a Webhook si existe
            if cfg.get("webhook_url"):
                fail_payload = {
                    "event": "database_backup_failed",
                    "status": "error",
                    "system": "BioControl ZKTeco SenseFace 2A",
                    "error": str(e),
                    "trigger": trigger_source,
                    "completed_at": datetime.now(TZ_ECUADOR).strftime("%Y-%m-%d %H:%M:%S")
                }
                BackupService.send_webhook_notification(cfg["webhook_url"], fail_payload)

            db.add(AuditLog(
                user_id=current_user_id,
                action="BACKUP",
                entity="database_pg",
                details=f"ERROR en respaldo de base de datos: {str(e)}"
            ))
            db.commit()
            raise

        finally:
            # 5. El archivo se conserva en data/backups; solo se eliminan los antiguos según la retención
            try:
                removed = BackupService.apply_retention()
                if removed:
                    logger.info(f"Retención de respaldos: {removed} archivos antiguos eliminados.")
            except Exception as ret_err:
                logger.warning(f"Aviso al aplicar retención de respaldos: {ret_err}")

    @staticmethod
    def get_backup_history(db: Session, limit: int = 10):
        """Retorna el historial reciente de respaldos registrados en auditoría."""
        logs = db.query(AuditLog).filter(
            AuditLog.action == "BACKUP"
        ).order_by(AuditLog.created_at.desc()).limit(limit).all()

        history = []
        for l in logs:
            if l.created_at.tzinfo is None:
                dt_ec = l.created_at.replace(tzinfo=ZoneInfo("UTC")).astimezone(TZ_ECUADOR)
            else:
                dt_ec = l.created_at.astimezone(TZ_ECUADOR)
            history.append({
                "id": l.id,
                "created_at": dt_ec.strftime("%Y-%m-%d %H:%M:%S"),
                "user": l.user.username if l.user else "Sistema (Programado)",
                "details": l.details,
                "status": "success" if "ERROR" not in (l.details or "") else "error"
            })
        return history

    @staticmethod
    def create_json_backup(db: Session) -> str:
        """Genera un archivo JSON consolidado con todos los datos del sistema para copia de seguridad."""
        def default_serializer(obj):
            if isinstance(obj, (datetime, date)):
                return obj.isoformat()
            if isinstance(obj, time):
                return obj.strftime("%H:%M:%S")
            raise TypeError(f"Type {type(obj)} not serializable")

        data = {
            "metadata": {
                "generated_at": datetime.utcnow().isoformat(),
                "system": "BioControl ZKTeco SenseFace 2A",
                "version": __version__,
                "type": "exportacion_parcial",
                "note": "Exportación parcial (catálogos y marcaciones crudas). Para un respaldo completo use el archivo .backup de PostgreSQL."
            },
            "holidays": [
                {"name": h.name, "date": h.date.isoformat(), "is_recurring": h.is_recurring}
                for h in db.query(Holiday).all()
            ],
            "departments": [
                {"id": d.id, "code": d.code, "name": d.name, "description": d.description}
                for d in db.query(Department).all()
            ],
            "shifts": [
                {
                    "id": s.id, "code": s.code, "name": s.name, "shift_type": s.shift_type,
                    "entry_time": s.entry_time.strftime("%H:%M:%S") if s.entry_time else None,
                    "exit_time": s.exit_time.strftime("%H:%M:%S") if s.exit_time else None,
                    "grace_period_minutes": s.grace_period_minutes,
                    "late_tolerance_minutes": s.late_tolerance_minutes,
                    "early_departure_tolerance_minutes": s.early_departure_tolerance_minutes,
                    "has_break": s.has_break, "break_duration_minutes": s.break_duration_minutes,
                    "is_overnight": s.is_overnight, "expected_work_minutes": s.expected_work_minutes,
                    "is_active": s.is_active
                }
                for s in db.query(Shift).all()
            ],
            "employees": [
                {
                    "id": e.id, "employee_code": e.employee_code, "biometric_pin": e.biometric_pin,
                    "first_name": e.first_name, "last_name": e.last_name, "document_id": e.document_id,
                    "department_id": e.department_id, "email": e.email, "phone": e.phone,
                    "position": e.position, "is_active": e.is_active
                }
                for e in db.query(Employee).all()
            ],
            "devices": [
                {
                    "id": d.id, "name": d.name, "ip_address": d.ip_address, "port": d.port,
                    "comm_key": d.comm_key, "connection_type": d.connection_type,
                    "model": d.model, "serial_number": d.serial_number, "auto_sync_enabled": d.auto_sync_enabled
                }
                for d in db.query(Device).all()
            ],
            "attendance_raw": [
                {
                    "id": r.id, "device_id": r.device_id, "user_pin": r.user_pin,
                    "employee_id": r.employee_id, "timestamp": r.timestamp.isoformat(),
                    "punch_state": r.punch_state, "verify_type": r.verify_type, "source": r.source
                }
                for r in db.query(AttendanceRaw).yield_per(2000)
            ]
        }

        audit = AuditLog(
            action="BACKUP",
            entity="system",
            details="Exportación parcial descargada en formato JSON (catálogos y marcaciones crudas)."
        )
        db.add(audit)
        db.commit()

        return json.dumps(data, indent=2, default=default_serializer)

    @staticmethod
    def restore_from_json(db: Session, json_content: str) -> Dict[str, Any]:
        """Restaura los datos desde un archivo JSON de respaldo previo."""
        data = json.loads(json_content)
        
        # 1. Departamentos
        dept_count = 0
        for d in data.get("departments", []):
            if not db.query(Department).filter(Department.code == d["code"]).first():
                db.add(Department(code=d["code"], name=d["name"], description=d.get("description")))
                dept_count += 1
        db.commit()

        # 2. Turnos
        shift_count = 0
        for s in data.get("shifts", []):
            if not db.query(Shift).filter(Shift.code == s["code"]).first():
                entry_t = datetime.strptime(s["entry_time"], "%H:%M:%S").time() if s.get("entry_time") else time(8, 0)
                exit_t = datetime.strptime(s["exit_time"], "%H:%M:%S").time() if s.get("exit_time") else time(17, 0)
                db.add(Shift(
                    code=s["code"], name=s["name"], shift_type=s.get("shift_type", "fixed"),
                    entry_time=entry_t, exit_time=exit_t,
                    grace_period_minutes=s.get("grace_period_minutes", 5),
                    late_tolerance_minutes=s.get("late_tolerance_minutes", 30),
                    is_overnight=s.get("is_overnight", False),
                    expected_work_minutes=s.get("expected_work_minutes", 480)
                ))
                shift_count += 1
        db.commit()

        # 3. Empleados
        emp_count = 0
        for e in data.get("employees", []):
            if not db.query(Employee).filter(Employee.employee_code == e["employee_code"]).first():
                db.add(Employee(
                    employee_code=e["employee_code"], biometric_pin=e["biometric_pin"],
                    first_name=e["first_name"], last_name=e["last_name"],
                    document_id=e.get("document_id"), department_id=e.get("department_id"),
                    position=e.get("position"), email=e.get("email"), phone=e.get("phone"),
                    is_active=e.get("is_active", True)
                ))
                emp_count += 1
        db.commit()

        # 3.1 Feriados
        for h in data.get("holidays", []):
            try:
                h_date = date.fromisoformat(h["date"])
            except Exception:
                continue
            if not db.query(Holiday).filter(Holiday.date == h_date).first():
                db.add(Holiday(name=h.get("name", "Feriado"), date=h_date, is_recurring=bool(h.get("is_recurring"))))
        db.commit()

        # 4. Marcaciones
        raw_count = 0
        for r in data.get("attendance_raw", []):
            ts = datetime.fromisoformat(r["timestamp"])
            if not db.query(AttendanceRaw).filter(
                AttendanceRaw.user_pin == r["user_pin"],
                AttendanceRaw.timestamp == ts,
                AttendanceRaw.punch_state == r.get("punch_state", 0)
            ).first():
                db.add(AttendanceRaw(
                    user_pin=r["user_pin"],
                    employee_id=r.get("employee_id"),
                    timestamp=ts,
                    punch_state=r.get("punch_state", 0),
                    verify_type=r.get("verify_type", 15),
                    source=r.get("source", "backup_restore")
                ))
                raw_count += 1
        db.commit()

        audit = AuditLog(
            action="RESTORE",
            entity="system",
            details=f"Importación parcial desde JSON. Nuevos: {emp_count} empleados, {raw_count} marcaciones."
        )
        db.add(audit)
        db.commit()

        return {
            "status": "success",
            "departments_restored": dept_count,
            "shifts_restored": shift_count,
            "employees_restored": emp_count,
            "raw_punches_restored": raw_count,
            "message": ("Importación parcial completada: se agregaron catálogos y marcaciones que no existían. "
                        "No incluye asistencia calculada, correcciones ni usuarios; para restaurar todo use el .backup con pg_restore.")
        }
