"""Versión oficial de BioControl. Fuente única: archivo VERSION en la raíz del proyecto."""
import os

_VERSION_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "VERSION")

try:
    with open(_VERSION_FILE, encoding="utf-8") as _f:
        __version__ = _f.read().strip() or "1.0.0"
except OSError:
    __version__ = "1.0.0"

# Fecha de publicación de la versión y commit (este último lo inyecta el build de Docker)
RELEASE_DATE = "2026-12-07"
GIT_COMMIT = os.getenv("APP_GIT_COMMIT", "")
