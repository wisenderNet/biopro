import time
import sys
import os
import logging
from sqlalchemy import text

# Agregar directorio raíz al PYTHONPATH
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.database import engine, SessionLocal, Base
from app.config import settings
import app.models
from app.models.user import User
from app.services.auth_service import AuthService

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("init_db")

def init_database(max_retries=15, delay=2):
    logger.info("Esperando a que la base de datos PostgreSQL esté lista...")
    connected = False
    for attempt in range(1, max_retries + 1):
        try:
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            connected = True
            logger.info("¡Conexión con PostgreSQL exitosa!")
            break
        except Exception as e:
            logger.warning(f"Intento {attempt}/{max_retries} fallido ({e}). Reintentando en {delay}s...")
            time.sleep(delay)

    if not connected:
        logger.error("No se pudo conectar a PostgreSQL tras varios intentos.")
        sys.exit(1)

    # Crear tablas
    logger.info("Creando/verificando tablas en la base de datos...")
    Base.metadata.create_all(bind=engine)
    from app.migrations import run_migrations
    run_migrations(engine)
    logger.info("Tablas y migraciones verificadas correctamente.")

    # Crear usuario administrador si no existe
    db = SessionLocal()
    try:
        admin_user = db.query(User).filter(User.username == settings.DEFAULT_ADMIN_USER).first()
        if not admin_user:
            from app.config import INSECURE_ADMIN_PASSWORDS
            import secrets as _secrets
            password = settings.DEFAULT_ADMIN_PASSWORD
            generated = False
            if not password or password in INSECURE_ADMIN_PASSWORDS or len(password) < settings.PASSWORD_MIN_LENGTH:
                password = _secrets.token_urlsafe(12)
                generated = True
            logger.info(f"Creando usuario administrador inicial: '{settings.DEFAULT_ADMIN_USER}'...")
            admin_user = User(
                username=settings.DEFAULT_ADMIN_USER,
                email=settings.DEFAULT_ADMIN_EMAIL,
                hashed_password=AuthService.get_password_hash(password),
                full_name="Administrador Principal",
                role="admin",
                allowed_modules="all",
                is_active=True
            )
            db.add(admin_user)
            db.commit()
            if generated:
                pw_file = os.path.join(settings.DATA_DIR, "initial_admin_password.txt")
                try:
                    os.makedirs(settings.DATA_DIR, exist_ok=True)
                    with open(pw_file, "w", encoding="utf-8") as f:
                        f.write(f"usuario: {settings.DEFAULT_ADMIN_USER}\ncontraseña: {password}\n")
                    os.chmod(pw_file, 0o600)
                except OSError:
                    pass
                logger.warning("=" * 70)
                logger.warning(f"Contraseña inicial generada para '{settings.DEFAULT_ADMIN_USER}': {password}")
                logger.warning(f"También guardada en {pw_file}. Cámbiela al ingresar y borre ese archivo.")
                logger.warning("=" * 70)
            else:
                logger.info(f"Usuario '{settings.DEFAULT_ADMIN_USER}' creado con la contraseña definida en .env.")
        else:
            logger.info(f"Usuario administrador '{settings.DEFAULT_ADMIN_USER}' ya existe.")
    finally:
        db.close()

if __name__ == "__main__":
    init_database()
