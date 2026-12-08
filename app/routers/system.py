from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, File, Body, BackgroundTasks
from fastapi.responses import Response, FileResponse
from sqlalchemy.orm import Session
from datetime import date, datetime
from zoneinfo import ZoneInfo
from typing import List, Optional
from app.database import get_db
from app.models.employee import Employee
from app.models.department import Department
from app.models.device import Device
from app.models.attendance_record import AttendanceProcessed
from app.models.attendance_raw import AttendanceRaw
from app.models.audit import AuditLog
from app.models.holiday import Holiday
from app.models.leave import Leave
from app.schemas.department import DepartmentCreate, DepartmentOut
from app.services.backup_service import BackupService
from app.services.auth_service import AuthService

router = APIRouter(prefix="/api/system", tags=["Sistema, Diagnósticos y Auditoría"])


@router.get("/version")
def get_version():
    """Versión en ejecución (pública: se muestra en el login y en el dashboard)."""
    from app.version import __version__, RELEASE_DATE, GIT_COMMIT
    return {"version": __version__, "release_date": RELEASE_DATE, "commit": GIT_COMMIT[:12] or None}

def _baja_alerts(db) -> int:
    from app.services.baja_review import count_alerts
    return count_alerts(db)


@router.get("/stats")
def get_dashboard_stats(db: Session = Depends(get_db), user=Depends(AuthService.require_module("dashboard"))):
    """Métricas en tiempo real basadas exclusivamente en datos reales de la base de datos."""
    from app.version import __version__
    today = date.today()

    total_employees = db.query(Employee).filter(Employee.is_active == True).count()
    total_devices = db.query(Device).count()
    online_devices = db.query(Device).filter(Device.status == "online").count()
    
    # Asistencias de hoy
    today_records = db.query(AttendanceProcessed).filter(AttendanceProcessed.date == today).all()
    today_present = sum(1 for r in today_records if r.status in ("present", "late", "early_departure", "in_progress"))
    today_late = sum(1 for r in today_records if r.status == "late" or r.late_minutes > 0)
    today_absent = sum(1 for r in today_records if r.status == "absent")
    pending_incidents = sum(1 for r in today_records if r.status in ("missing_punch", "absent"))

    # Última sincronización registrada
    last_raw = db.query(AttendanceRaw).order_by(AttendanceRaw.timestamp.desc()).first()
    last_sync = last_raw.timestamp.strftime("%Y-%m-%d %H:%M:%S") if last_raw else "Sin registros"

    # Dispositivo principal real
    primary_device = db.query(Device).filter(Device.status == "online").first() or db.query(Device).first()
    device_info = None
    if primary_device:
        device_info = {
            "id": primary_device.id,
            "name": primary_device.name,
            "ip_address": primary_device.ip_address,
            "port": primary_device.port,
            "connection_type": primary_device.connection_type,
            "model": primary_device.model,
            "status": primary_device.status,
            "serial_number": primary_device.serial_number,
            "last_sync_at": primary_device.last_sync_at.strftime("%Y-%m-%d %H:%M:%S") if primary_device.last_sync_at else last_sync
        }

    return {
        "today_date": str(today),
        "total_employees": total_employees,
        "today_present": today_present,
        "today_late": today_late,
        "today_absent": today_absent,
        "total_devices": total_devices,
        "online_devices": online_devices,
        "pending_incidents": pending_incidents,
        "baja_alerts": _baja_alerts(db),
        "last_sync": last_sync,
        "primary_device": device_info,
        "app_version": __version__
    }

@router.get("/departments", response_model=List[DepartmentOut])
def list_departments(db: Session = Depends(get_db), user=Depends(AuthService.require_user)):
    return db.query(Department).order_by(Department.name.asc()).all()


@router.post("/departments", response_model=DepartmentOut)
def create_department(data: DepartmentCreate, db: Session = Depends(get_db),
                      user=Depends(AuthService.require_module_write("employees"))):
    code = (data.code or "").strip()
    name = (data.name or "").strip()
    if not code or not name:
        raise HTTPException(status_code=400, detail="Código y nombre del departamento son obligatorios.")
    if db.query(Department).filter(Department.code == code).first():
        raise HTTPException(status_code=400, detail="El código de departamento ya existe.")
    dept = Department(code=code[:20], name=name[:100], description=data.description)
    db.add(dept)
    db.add(AuditLog(user_id=user.id, action="CREATE", entity="department", details=f"Departamento creado: {name} ({code})"))
    db.commit()
    db.refresh(dept)
    return dept


@router.put("/departments/{dept_id}", response_model=DepartmentOut)
def update_department(dept_id: int, data: DepartmentCreate, db: Session = Depends(get_db),
                      user=Depends(AuthService.require_module_write("employees"))):
    dept = db.query(Department).filter(Department.id == dept_id).first()
    if not dept:
        raise HTTPException(status_code=404, detail="Departamento no encontrado")
    code = (data.code or "").strip()
    name = (data.name or "").strip()
    if not code or not name:
        raise HTTPException(status_code=400, detail="Código y nombre del departamento son obligatorios.")
    if db.query(Department).filter(Department.code == code, Department.id != dept_id).first():
        raise HTTPException(status_code=400, detail="El código de departamento ya existe.")
    old = f"{dept.name} ({dept.code})"
    dept.code, dept.name, dept.description = code[:20], name[:100], data.description
    db.add(AuditLog(user_id=user.id, action="UPDATE", entity="department", entity_id=str(dept.id),
                    details=f"Departamento actualizado: {old} -> {dept.name} ({dept.code})"))
    db.commit()
    db.refresh(dept)
    return dept


@router.delete("/departments/{dept_id}")
def delete_department(dept_id: int, db: Session = Depends(get_db), user=Depends(AuthService.require_role(["admin"]))):
    dept = db.query(Department).filter(Department.id == dept_id).first()
    if not dept:
        raise HTTPException(status_code=404, detail="Departamento no encontrado")
    count = db.query(Employee).filter(Employee.department_id == dept_id).count()
    if count:
        raise HTTPException(status_code=400, detail=f"El departamento tiene {count} empleado(s). Reasígnelos antes de eliminarlo.")
    db.add(AuditLog(user_id=user.id, action="DELETE", entity="department", entity_id=str(dept.id),
                    details=f"Departamento eliminado: {dept.name} ({dept.code})"))
    db.delete(dept)
    db.commit()
    return {"message": "Departamento eliminado"}


@router.get("/audit-logs")
def list_audit_logs(limit: int = Query(200, ge=1, le=1000), db: Session = Depends(get_db), user=Depends(AuthService.require_module("system"))):
    logs = db.query(AuditLog).order_by(AuditLog.created_at.desc()).limit(limit).all()
    return [
        {
            "id": l.id,
            "created_at": l.created_at.strftime("%Y-%m-%d %H:%M:%S"),
            "action": l.action,
            "entity": l.entity,
            "entity_id": l.entity_id,
            "details": l.details,
            "user": l.user.username if l.user else "Sistema"
        }
        for l in logs
    ]

@router.get("/backup/download")
def download_backup(db: Session = Depends(get_db), user=Depends(AuthService.require_role(["admin"]))):
    backup_json = BackupService.create_json_backup(db)
    filename = f"backup_biocontrol_{datetime.now(ZoneInfo('America/Guayaquil')).strftime('%Y%m%d_%H%M%S')}.json"
    return Response(
        content=backup_json,
        media_type="application/json",
        headers={"Content-Disposition": f"attachment; filename={filename}"}
    )

@router.post("/backup/restore")
async def restore_backup(file: UploadFile = File(...), db: Session = Depends(get_db), user=Depends(AuthService.require_role(["admin"]))):
    content = await file.read()
    try:
        return BackupService.restore_from_json(db, content.decode("utf-8"))
    except (ValueError, KeyError) as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=f"Archivo de respaldo JSON no válido: {e}")

@router.get("/backup/settings")
def get_backup_settings(db: Session = Depends(get_db), user=Depends(AuthService.require_role(["admin"]))):
    """Obtiene la configuración actual de respaldos automáticos, S3 y Webhook."""
    return BackupService.get_settings(db, mask_secrets=True)

@router.post("/backup/settings")
def save_backup_settings(data: dict = Body(...), db: Session = Depends(get_db), user=Depends(AuthService.require_role(["admin"]))):
    """Guarda la configuración de respaldos automáticos y reprograma la alarma diaria."""
    try:
        res = BackupService.save_settings(db, data)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    db.add(AuditLog(user_id=user.id, action="UPDATE", entity="backup_settings", details="Configuración de respaldos actualizada"))
    db.commit()
    return res

@router.post("/backup/test-s3")
def test_s3_connection(data: dict = Body(...), db: Session = Depends(get_db), user=Depends(AuthService.require_role(["admin"]))):
    """Prueba la conexión al Bucket de Amazon S3 con las credenciales indicadas."""
    # Si la clave viene enmascarada, tomar la clave guardada en la base de datos
    if "••••" in str(data.get("s3_secret_key", "")):
        saved_cfg = BackupService.get_settings(db, mask_secrets=False)
        data["s3_secret_key"] = saved_cfg.get("s3_secret_key")
    return BackupService.test_s3_connection(data)

@router.post("/backup/test-webhook")
def test_webhook_connection(data: dict = Body(...), user=Depends(AuthService.require_role(["admin"]))):
    """Envía un ping de prueba a la URL de Webhook indicada."""
    url = data.get("webhook_url", "")
    if not url:
        raise HTTPException(status_code=400, detail="Debe indicar una URL de Webhook válida.")
    
    test_payload = {
        "event": "test_ping",
        "status": "success",
        "system": "BioControl ZKTeco SenseFace 2A",
        "message": "Prueba de conectividad Webhook ejecutada correctamente desde el sistema de asistencia.",
        "timestamp": datetime.utcnow().isoformat()
    }
    res = BackupService.send_webhook_notification(url, test_payload)
    if res.get("status") == "error":
        raise HTTPException(status_code=400, detail=f"Fallo al contactar el Webhook: {res.get('message')}")
    return res

@router.post("/backup/run-now")
def run_backup_now(db: Session = Depends(get_db), user=Depends(AuthService.require_role(["admin"]))):
    """Ejecuta el pipeline completo de respaldo (dump .backup, subida a S3 y webhook) en este momento."""
    try:
        res = BackupService.run_full_backup_pipeline(db, trigger_source=f"manual ({user.username})", current_user_id=user.id)
        return res
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/backup/history")
def get_backup_history(limit: int = 10, db: Session = Depends(get_db), user=Depends(AuthService.require_role(["admin"]))):
    """Retorna los últimos respaldos ejecutados con su estado y trazabilidad."""
    return BackupService.get_backup_history(db, limit=limit)

@router.get("/backup/files")
def list_backup_files(user=Depends(AuthService.require_role(["admin"]))):
    """Respaldos .backup guardados en el volumen data/backups."""
    return BackupService.list_backup_files()


@router.get("/backup/files/{filename}")
def download_backup_file(filename: str, user=Depends(AuthService.require_role(["admin"]))):
    try:
        path = BackupService.resolve_backup_file(filename)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return FileResponse(path=path, filename=filename, media_type="application/octet-stream")


@router.get("/backup/download-pg")
def download_pg_backup(db: Session = Depends(get_db), user=Depends(AuthService.require_role(["admin"]))):
    """Genera un .backup nuevo (queda guardado en data/backups) y lo descarga."""
    try:
        filepath, filename, size_bytes = BackupService.create_pg_dump_backup()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"No se pudo generar el respaldo: {e}")
    db.add(AuditLog(user_id=user.id, action="BACKUP", entity="database_pg",
                    details=f"Respaldo .backup generado y descargado: {filename}"))
    db.commit()
    return FileResponse(path=filepath, filename=filename, media_type="application/octet-stream")
