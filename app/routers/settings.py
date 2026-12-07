import os
import time
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File
from sqlalchemy.orm import Session
from typing import Optional

from app.database import get_db
from app.models.company_setting import CompanySetting
from app.models.audit import AuditLog
from app.schemas.company_setting import CompanySettingOut, CompanySettingUpdate, CompanySettingPublic
from app.services.auth_service import AuthService

router = APIRouter(prefix="/api/settings", tags=["Configuración y Marca Corporativa"])

BRANDING_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static", "uploads", "branding")
os.makedirs(BRANDING_DIR, exist_ok=True)

# SVG no se acepta: puede contener scripts y se sirve desde el mismo dominio
ALLOWED_LOGO_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}
ALLOWED_FAVICON_EXTENSIONS = {".ico", ".png"}
MAX_LOGO_SIZE = 5 * 1024 * 1024  # 5MB
MAX_FAVICON_SIZE = 1 * 1024 * 1024  # 1MB

def _check_image_signature(content: bytes, ext: str) -> None:
    """Verifica que el contenido sea realmente una imagen del tipo indicado."""
    signatures = {
        ".png": [b"\x89PNG\r\n\x1a\n"],
        ".jpg": [b"\xff\xd8\xff"],
        ".jpeg": [b"\xff\xd8\xff"],
        ".webp": [b"RIFF"],
        ".ico": [b"\x00\x00\x01\x00", b"\x89PNG\r\n\x1a\n"],
    }
    if not any(content.startswith(sig) for sig in signatures.get(ext, [])):
        raise HTTPException(status_code=400, detail="El archivo no es una imagen válida del tipo indicado.")


@router.get("/public", response_model=CompanySettingPublic)
def get_public_settings(db: Session = Depends(get_db)):
    """Retorna los datos públicos de marca (nombre, logo y favicon) para la pantalla de Login y título del navegador."""
    return CompanySetting.get_settings(db)

@router.get("", response_model=CompanySettingOut)
def get_company_settings(db: Session = Depends(get_db), user=Depends(AuthService.require_user)):
    """Obtiene la configuración empresarial y de marca completa."""
    return CompanySetting.get_settings(db)

@router.put("", response_model=CompanySettingOut)
def update_company_settings(
    data: CompanySettingUpdate,
    db: Session = Depends(get_db),
    user=Depends(AuthService.require_role(["admin"]))
):
    """Actualiza la identidad corporativa y membretes de reportes oficiales."""
    setting = CompanySetting.get_settings(db)
    update_dict = data.model_dump(exclude_unset=True)

    for k, v in update_dict.items():
        setattr(setting, k, v)

    # Registrar en pista de auditoría
    audit = AuditLog(
        user_id=user.id,
        action="UPDATE",
        entity="CompanySetting",
        entity_id=setting.id,
        details=f"Actualización de configuración corporativa: {list(update_dict.keys())}"
    )
    db.add(audit)
    db.commit()
    db.refresh(setting)
    return setting

@router.post("/upload-logo")
async def upload_company_logo(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user=Depends(AuthService.require_role(["admin"]))
):
    """Sube el logotipo oficial de la empresa para la barra superior, login y reportes."""
    ext = os.path.splitext(file.filename or "")[1].lower()
    if ext not in ALLOWED_LOGO_EXTENSIONS:
        raise HTTPException(status_code=400, detail=f"Extensión no permitida. Use: {', '.join(ALLOWED_LOGO_EXTENSIONS)}")

    content = await file.read()
    if len(content) > MAX_LOGO_SIZE:
        raise HTTPException(status_code=400, detail="El archivo excede el tamaño máximo permitido de 5MB.")
    _check_image_signature(content, ext)

    # Guardar archivo con timestamp para invalidar caché de navegador
    filename = f"logo_{int(time.time())}{ext}"
    filepath = os.path.join(BRANDING_DIR, filename)
    with open(filepath, "wb") as f:
        f.write(content)

    setting = CompanySetting.get_settings(db)
    # Limpiar logo anterior si existía
    if setting.logo_url and setting.logo_url.startswith("/static/uploads/branding/"):
        old_filename = os.path.basename(setting.logo_url)
        old_path = os.path.join(BRANDING_DIR, old_filename)
        if os.path.exists(old_path) and old_filename != filename:
            try:
                os.remove(old_path)
            except Exception:
                pass

    logo_url = f"/static/uploads/branding/{filename}"
    setting.logo_url = logo_url

    audit = AuditLog(
        user_id=user.id,
        action="UPLOAD_LOGO",
        entity="CompanySetting",
        entity_id=setting.id,
        details=f"Nuevo logotipo subido: {filename}"
    )
    db.add(audit)
    db.commit()
    db.refresh(setting)

    return {"message": "Logotipo actualizado exitosamente", "logo_url": logo_url}

@router.delete("/logo")
def delete_company_logo(
    db: Session = Depends(get_db),
    user=Depends(AuthService.require_role(["admin"]))
):
    """Elimina el logotipo personalizado y restaura el ícono predeterminado."""
    setting = CompanySetting.get_settings(db)
    if setting.logo_url and setting.logo_url.startswith("/static/uploads/branding/"):
        old_path = os.path.join(BRANDING_DIR, os.path.basename(setting.logo_url))
        if os.path.exists(old_path):
            try:
                os.remove(old_path)
            except Exception:
                pass
    setting.logo_url = None
    db.commit()
    db.refresh(setting)
    return {"message": "Logotipo eliminado exitosamente"}

@router.post("/upload-favicon")
async def upload_company_favicon(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user=Depends(AuthService.require_role(["admin"]))
):
    """Sube el favicon para la pestaña del navegador."""
    ext = os.path.splitext(file.filename or "")[1].lower()
    if ext not in ALLOWED_FAVICON_EXTENSIONS:
        raise HTTPException(status_code=400, detail=f"Extensión no permitida. Use: {', '.join(ALLOWED_FAVICON_EXTENSIONS)}")

    content = await file.read()
    if len(content) > MAX_FAVICON_SIZE:
        raise HTTPException(status_code=400, detail="El archivo de favicon no debe superar 1MB.")
    _check_image_signature(content, ext)

    filename = f"favicon_{int(time.time())}{ext}"
    filepath = os.path.join(BRANDING_DIR, filename)
    with open(filepath, "wb") as f:
        f.write(content)

    setting = CompanySetting.get_settings(db)
    if setting.favicon_url and setting.favicon_url.startswith("/static/uploads/branding/"):
        old_path = os.path.join(BRANDING_DIR, os.path.basename(setting.favicon_url))
        if os.path.exists(old_path) and os.path.basename(setting.favicon_url) != filename:
            try:
                os.remove(old_path)
            except Exception:
                pass

    favicon_url = f"/static/uploads/branding/{filename}"
    setting.favicon_url = favicon_url

    audit = AuditLog(
        user_id=user.id,
        action="UPLOAD_FAVICON",
        entity="CompanySetting",
        entity_id=setting.id,
        details=f"Nuevo favicon subido: {filename}"
    )
    db.add(audit)
    db.commit()
    db.refresh(setting)

    return {"message": "Favicon actualizado exitosamente", "favicon_url": favicon_url}

@router.delete("/favicon")
def delete_company_favicon(
    db: Session = Depends(get_db),
    user=Depends(AuthService.require_role(["admin"]))
):
    """Elimina el favicon personalizado."""
    setting = CompanySetting.get_settings(db)
    if setting.favicon_url and setting.favicon_url.startswith("/static/uploads/branding/"):
        old_path = os.path.join(BRANDING_DIR, os.path.basename(setting.favicon_url))
        if os.path.exists(old_path):
            try:
                os.remove(old_path)
            except Exception:
                pass
    setting.favicon_url = None
    db.commit()
    db.refresh(setting)
    return {"message": "Favicon eliminado exitosamente"}
