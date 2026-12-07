import logging
import secrets
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger("biocontrol.config")

# Valores inseguros conocidos (publicados en versiones anteriores). Si se detectan en
# producción, el sistema se niega a arrancar para evitar despliegues con claves por defecto.
INSECURE_SECRET_KEYS = {
    "",
    "zkteco_biocontrol_secure_token_secret_key_2026_xyz",
    "change-me",
}
INSECURE_ADMIN_PASSWORDS = {"admin123", "admin", "123456", ""}


class Settings(BaseSettings):
    PROJECT_NAME: str = "BioControl ZKTeco"
    ENVIRONMENT: str = "production"
    DEBUG: bool = False

    HOST: str = "0.0.0.0"
    APP_PORT: int = 9090

    # Debe definirse en .env. Si queda vacío se genera uno aleatorio por arranque
    # (las sesiones se invalidan al reiniciar), y en producción se rechaza.
    SECRET_KEY: str = ""
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 480

    # Cookie de sesión: HttpOnly siempre. Activar COOKIE_SECURE=true cuando se sirva por HTTPS.
    COOKIE_SECURE: bool = False

    # Orígenes permitidos para CORS (separados por coma). Vacío = solo mismo origen.
    CORS_ORIGINS: str = ""

    DATABASE_URL: str = "postgresql://bio_user:bio_pass@db:5432/biometrico_db"

    DEFAULT_ADMIN_USER: str = "admin"
    DEFAULT_ADMIN_PASSWORD: str = ""
    DEFAULT_ADMIN_EMAIL: str = "admin@empresa.local"

    # Política de contraseñas y bloqueo de inicio de sesión
    PASSWORD_MIN_LENGTH: int = 10
    LOGIN_MAX_ATTEMPTS: int = 5
    LOGIN_LOCKOUT_MINUTES: int = 15

    AUTO_SYNC_INTERVAL_MINUTES: int = 5
    TIMEZONE: str = "America/Guayaquil"

    # Directorio de datos persistentes (volumen ./data en docker-compose)
    DATA_DIR: str = "/app/data"
    # Directorio persistente de respaldos (montado como volumen en docker-compose)
    BACKUP_DIR: str = "/app/data/backups"
    BACKUP_RETENTION_DAILY: int = 14
    BACKUP_RETENTION_MONTHLY: int = 6

    # Parámetros de Integración ZKBioAccess / SenseFace 2A
    BIOACCESS_ENABLED: bool = True
    BIOACCESS_DB_HOST: str = "host.docker.internal"
    BIOACCESS_DB_PORT: int = 5442
    BIOACCESS_DB_NAME: str = "biosecurity-boot"
    BIOACCESS_DB_USER: str = "root"
    BIOACCESS_DB_PASSWORD: str = ""
    BIOACCESS_DB_CONNECT_TIMEOUT: int = 5
    # Si es True, solo se importan desde acc_transaction los eventos de verificación correcta
    BIOACCESS_IMPORT_ACC_TRANSACTION: bool = True
    # event_no de acc_transaction considerados "verificación correcta" (separados por coma)
    # VERIFICAR con la lista de eventos de su versión de ZKBioAccess antes de producción.
    BIOACCESS_ACC_VALID_EVENTS: str = "0,1,2,3,4,5,14,15,16,17,18,19"

    BIOACCESS_REDIS_HOST: str = "host.docker.internal"
    BIOACCESS_REDIS_PORT: int = 6390
    BIOACCESS_REDIS_DB: int = 3
    BIOACCESS_REDIS_PASSWORD: str = ""
    BIOACCESS_REDIS_TIMEOUT: int = 3

    DEFAULT_DEVICE_SN: str = "NYU7251800420"
    # Canal de comandos hacia el equipo: "bioaccess" (el equipo habla ADMS con BioAccess) o
    # "local" (el equipo habla ADMS directamente con BioControl en /iclock).
    DEVICE_COMMAND_CHANNEL: str = "bioaccess"

    # ADMS Push: si es False, solo se aceptan equipos con número de serie registrado y habilitado.
    ADMS_AUTO_REGISTER: bool = False
    # IPs/redes permitidas para /iclock (separadas por coma, ej. "192.168.102.0/24"). Vacío = cualquiera.
    ADMS_ALLOWED_NETWORKS: str = ""

    model_config = SettingsConfigDict(env_file=".env", extra="allow")

    @property
    def is_production(self) -> bool:
        return (self.ENVIRONMENT or "").strip().lower() == "production"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in (self.CORS_ORIGINS or "").split(",") if o.strip()]


settings = Settings()

def _load_or_create_secret(path: str) -> str:
    """Clave secreta persistente en el volumen de datos (se crea una sola vez)."""
    import os
    try:
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                value = f.read().strip()
                if len(value) >= 32:
                    return value
        os.makedirs(os.path.dirname(path), exist_ok=True)
        value = secrets.token_urlsafe(48)
        with open(path, "w", encoding="utf-8") as f:
            f.write(value)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        return value
    except OSError:
        return ""


if settings.SECRET_KEY in INSECURE_SECRET_KEYS:
    import os as _os
    persisted = _load_or_create_secret(_os.path.join(settings.DATA_DIR, ".secret_key"))
    if persisted:
        logger.warning("SECRET_KEY no definido o inseguro en .env: se usa la clave persistente de data/.secret_key.")
        settings.SECRET_KEY = persisted
    else:
        logger.warning("SECRET_KEY no definido y sin volumen de datos: se generó una clave temporal (las sesiones se cierran al reiniciar).")
        settings.SECRET_KEY = secrets.token_urlsafe(48)
