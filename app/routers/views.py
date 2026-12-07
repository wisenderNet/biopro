from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
import os

from app.version import __version__, RELEASE_DATE

router = APIRouter(tags=["Frontend Views"])

templates = Jinja2Templates(directory=os.path.join(os.path.dirname(__file__), "..", "templates"))

def _asset_version() -> str:
    """Parámetro de caché de app.js: cambia con la versión y con cada modificación del archivo."""
    js = os.path.join(os.path.dirname(__file__), "..", "static", "js", "app.js")
    try:
        stamp = int(os.path.getmtime(js))
    except OSError:
        stamp = 0
    return f"{__version__.replace('.', '_')}_{stamp}"


@router.get("/", response_class=HTMLResponse)
@router.get("/login", response_class=HTMLResponse)
def index_view(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={"app_version": __version__, "release_date": RELEASE_DATE, "asset_version": _asset_version()},
    )
