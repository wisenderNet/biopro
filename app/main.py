import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
import os

from app.config import settings
from app.version import __version__
from app.database import engine, Base
import app.models  # Asegura que todos los modelos se importen y registren

from app.routers import (
    views,
    auth,
    devices,
    employees,
    shifts,
    raw_logs,
    attendance,
    reports,
    adms,
    system,
    holidays,
    leaves,
    settings as settings_router
)
from app.services.sync_scheduler import start_scheduler, shutdown_scheduler

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)
logger = logging.getLogger("biocontrol")


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info(f"Iniciando BioControl ZKTeco SenseFace 2A v{__version__}...")
    try:
        Base.metadata.create_all(bind=engine)
        from app.migrations import run_migrations
        run_migrations(engine)
        logger.info("Tablas y migraciones de base de datos verificadas.")
    except Exception as e:
        logger.warning(f"Aviso al verificar tablas (se reintentará en scripts): {e}")

    start_scheduler()
    yield
    shutdown_scheduler()
    logger.info("BioControl detenido.")


app = FastAPI(
    title=settings.PROJECT_NAME,
    version=__version__,
    description="Sistema de Control Biométrico para ZKTeco SenseFace 2A con ingesta Pull TCP/IP, ADMS Push, sincronización BioAccess y motor de cálculo de asistencia.",
    lifespan=lifespan
)

# CORS: por defecto solo mismo origen. Orígenes adicionales explícitos vía CORS_ORIGINS.
if settings.cors_origin_list:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
    )

CONTENT_SECURITY_POLICY = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline'; "
    "style-src 'self' 'unsafe-inline' https://cdnjs.cloudflare.com; "
    "font-src 'self' data: https://cdnjs.cloudflare.com; "
    "img-src 'self' data: blob:; "
    "connect-src 'self'; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "frame-ancestors 'self'; "
    "form-action 'self'"
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    if not request.url.path.startswith("/iclock") and not request.url.path.startswith("/docs") \
            and not request.url.path.startswith("/redoc"):
        response.headers.setdefault("Content-Security-Policy", CONTENT_SECURITY_POLICY)
    if request.url.path.startswith("/static/uploads/") and request.url.path.lower().endswith(".svg"):
        # Un SVG subido nunca debe ejecutar scripts en el origen de la aplicación
        response.headers["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; sandbox"
    return response


static_dir = os.path.join(os.path.dirname(__file__), "static")
os.makedirs(static_dir, exist_ok=True)
app.mount("/static", StaticFiles(directory=static_dir), name="static")

app.include_router(views.router)
app.include_router(auth.router)
app.include_router(devices.router)
app.include_router(employees.router)
app.include_router(shifts.router)
app.include_router(raw_logs.router)
app.include_router(attendance.router)
app.include_router(reports.router)
app.include_router(holidays.router)
app.include_router(leaves.router)
app.include_router(adms.router)
app.include_router(system.router)
app.include_router(settings_router.router)
