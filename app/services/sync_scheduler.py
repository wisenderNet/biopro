import logging
from apscheduler.schedulers.background import BackgroundScheduler
from app.database import SessionLocal
from app.models.device import Device
from app.services.zkteco_connector import ZKTecoConnectorService
from app.config import settings

logger = logging.getLogger(__name__)
scheduler = BackgroundScheduler()

def scheduled_sync_job():
    """Tarea periódica que sincroniza automáticamente dispositivos activos."""
    db = SessionLocal()
    try:
        # 1. Dispositivos Pull legacy (si existen)
        devices = db.query(Device).filter(
            Device.auto_sync_enabled == True,
            Device.is_enabled == True,
            Device.connection_type == "pull"
        ).all()

        for d in devices:
            try:
                logger.info(f"Iniciando sincronización automática para {d.name} ({d.ip_address})")
                ZKTecoConnectorService.sync_device(db, d.id, sync_type="auto")
            except Exception as e:
                logger.error(f"Fallo en sync programada para {d.name}: {e}")

        # 2. Sincronización automática de marcaciones para dispositivos ADMS / repositorio central
        adms_devices = db.query(Device).filter(
            Device.auto_sync_enabled == True,
            Device.is_enabled == True,
            Device.connection_type == "adms"
        ).all()

        imported = False
        if adms_devices and settings.BIOACCESS_ENABLED:
            try:
                from app.services.biometric_import_service import BiometricImportService
                logger.info(f"Iniciando sincronización periódica para {len(adms_devices)} dispositivo(s) ADMS...")
                res = BiometricImportService.sync_from_biometric(db)
                imported = True
                logger.info(f"Sync periódica ADMS completada: {res.get('punches_synced', 0)} marcaciones nuevas.")
            except Exception as e:
                db.rollback()
                logger.warning(f"Aviso en sync periódica biométrica: {e}")

        # Mantener al día ayer y hoy (ausencias y jornadas nocturnas) aunque no haya importación
        if not imported:
            from datetime import date, timedelta
            from app.services.attendance_engine import AttendanceCalculationEngine
            today = date.today()
            AttendanceCalculationEngine.calculate_range(db, today - timedelta(days=1), today)
    except Exception as e:
        logger.error(f"Error en tarea de sincronización programada: {e}")
    finally:
        db.close()

def scheduled_backup_job():
    """Tarea diaria automática de respaldo PostgreSQL .backup y subida a Amazon S3."""
    db = SessionLocal()
    try:
        from app.services.backup_service import BackupService
        cfg = BackupService.get_settings(db, mask_secrets=False)
        if cfg.get("enabled", True):
            logger.info("Iniciando respaldo diario automático de PostgreSQL (21h00)...")
            res = BackupService.run_full_backup_pipeline(db, trigger_source="scheduled_cron")
            logger.info(f"Respaldo diario finalizado: {res.get('status')} - Archivo: {res.get('filename')}")
        else:
            logger.info("Respaldo diario omitido porque está deshabilitado en configuración.")
    except Exception as e:
        logger.error(f"Error en respaldo diario automático: {e}")
    finally:
        db.close()

def post_upgrade_recalculation_job():
    """
    Una vez por versión: recalcula el mes anterior y el actual con el motor nuevo, para que
    ningún registro quede con el cálculo de una versión anterior. Respeta correcciones
    manuales y períodos de nómina cerrados.
    """
    from datetime import date, timedelta
    from app.version import __version__
    from app.models.system_setting import SystemSetting
    from app.services.attendance_engine import AttendanceCalculationEngine

    key = f"recalc_after_upgrade_{__version__}"
    db = SessionLocal()
    try:
        flag = db.query(SystemSetting).filter(SystemSetting.key == key).first()
        if flag and flag.value == "done":
            return
        today = date.today()
        start = (today.replace(day=1) - timedelta(days=1)).replace(day=1)
        logger.info(f"Recálculo posterior a la actualización v{__version__}: {start} a {today}...")
        res = AttendanceCalculationEngine.calculate_range(db, start, today)
        if not flag:
            flag = SystemSetting(key=key, description=f"Recálculo automático tras actualizar a v{__version__}")
            db.add(flag)
        flag.value = "done"
        db.commit()
        logger.info(f"Recálculo posterior a la actualización completado: {res['days_processed']} jornadas, {res['errors']} errores.")
    except Exception as e:
        db.rollback()
        logger.error(f"Error en el recálculo posterior a la actualización: {e}")
    finally:
        db.close()


def reschedule_backup_job(hour: int, minute: int):
    """Actualiza dinámicamente la hora del respaldo sin necesidad de reiniciar el servidor."""
    if scheduler.running:
        scheduler.add_job(
            scheduled_backup_job,
            'cron',
            hour=hour,
            minute=minute,
            id='daily_db_backup',
            replace_existing=True,
            timezone='America/Guayaquil'
        )
        logger.info(f"Alarma de respaldo diario programada a las {hour:02d}:{minute:02d} (Ecuador).")

def start_scheduler():
    """Inicia el programador de sincronizaciones y respaldos en segundo plano."""
    interval = max(1, settings.AUTO_SYNC_INTERVAL_MINUTES)
    if not scheduler.running:
        scheduler.add_job(
            scheduled_sync_job,
            'interval',
            minutes=interval,
            id='zkteco_auto_sync',
            replace_existing=True,
            max_instances=1,
            coalesce=True
        )

        # Configurar hora de respaldo diario (21:00 por defecto)
        db = SessionLocal()
        try:
            from app.services.backup_service import BackupService
            cfg = BackupService.get_settings(db)
            time_str = cfg.get("schedule_time", "21:00")
            hour, minute = [int(p) for p in time_str.split(":")]
        except Exception:
            hour, minute = 21, 0
        finally:
            db.close()

        scheduler.add_job(
            scheduled_backup_job,
            'cron',
            hour=hour,
            minute=minute,
            id='daily_db_backup',
            replace_existing=True,
            timezone='America/Guayaquil',
            max_instances=1,
            coalesce=True
        )

        from datetime import datetime, timedelta
        scheduler.add_job(
            post_upgrade_recalculation_job,
            'date',
            run_date=datetime.now() + timedelta(seconds=45),
            id='post_upgrade_recalc',
            replace_existing=True
        )

        scheduler.start()
        logger.info(f"Programador iniciado: Sync cada {interval}m | Respaldo diario a las {hour:02d}:{minute:02d}.")

def shutdown_scheduler():
    if scheduler.running:
        scheduler.shutdown(wait=False)
        logger.info("Programador de sincronización detenido.")
