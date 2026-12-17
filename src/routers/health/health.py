from fastapi import APIRouter

from config.settings.general import get_general_settings
from lib.database.Database import Database

GENERAL_SETTINGS = get_general_settings()

public_router = APIRouter(
    prefix="/api/health",
    tags=["Health"],
)


@public_router.get("/")
def get_health() -> dict:
    """Cheap liveness probe for load balancers and uptime monitors."""
    database_status = "ok"
    try:
        Database.DB().health_check()
    except Exception:
        database_status = "unreachable"

    return {
        "status": "ok",
        "app": GENERAL_SETTINGS.app_name,
        "version": GENERAL_SETTINGS.version,
        "database": database_status,
    }
