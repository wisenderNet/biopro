from datetime import datetime
from zoneinfo import ZoneInfo

EC_TZ = ZoneInfo("America/Guayaquil")

def get_ecuador_now() -> datetime:
    """Retorna la fecha y hora actual en la zona horaria oficial de Ecuador (America/Guayaquil, UTC-5) sin microsegundos."""
    return datetime.now(EC_TZ).replace(tzinfo=None, microsecond=0)
