import logging
import time
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel
from redis import Redis
from sqlalchemy import Engine, text

from app.core.config import Settings, get_settings
from app.core.database import get_engine
from app.core.redis import get_redis

router = APIRouter(tags=["health"])
log = logging.getLogger(__name__)


class DependencyStatus(BaseModel):
    status: Literal["ok", "unavailable"]
    latency_ms: float | None = None
    detail: str | None = None


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    app: str
    version: str
    env: str
    time: datetime
    checks: dict[str, DependencyStatus]


def _check(name: str, probe) -> DependencyStatus:
    start = time.perf_counter()
    try:
        detail = probe()
        return DependencyStatus(status="ok", latency_ms=round((time.perf_counter() - start) * 1000, 1), detail=detail)
    except Exception as exc:  # noqa: BLE001 - any failure means "unavailable"; the cause is logged, not returned
        log.warning("dependency check failed", extra={"dependency": name, "error": type(exc).__name__})
        return DependencyStatus(status="unavailable", detail=type(exc).__name__)


def _probe_db(engine: Engine) -> str:
    with engine.connect() as conn:
        return "postgis " + conn.execute(text("SELECT postgis_lib_version()")).scalar_one()


def _probe_redis(client: Redis) -> None:
    client.ping()


@router.get("/health", response_model=HealthResponse, responses={503: {"model": HealthResponse}})
def health(
    response: Response,
    settings: Settings = Depends(get_settings),
    engine: Engine = Depends(get_engine),
    redis: Redis = Depends(get_redis),
) -> HealthResponse:
    """Backend, database (with PostGIS) and Redis status. 503 when any dependency is unavailable."""
    checks = {
        "database": _check("database", lambda: _probe_db(engine)),
        "redis": _check("redis", lambda: _probe_redis(redis)),
    }
    ok = all(c.status == "ok" for c in checks.values())
    if not ok:
        response.status_code = 503
    return HealthResponse(
        status="ok" if ok else "degraded",
        app=settings.app_name,
        version=settings.app_version,
        env=settings.app_env,
        time=datetime.now(UTC),
        checks=checks,
    )
