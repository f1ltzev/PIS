from fastapi.testclient import TestClient
from redis import Redis

from app.core.database import make_engine
from app.core.redis import get_redis
from app.main import create_app


def test_health_ok(db_url):
    app = create_app()
    engine = make_engine(db_url)
    from app.core.database import get_engine

    app.dependency_overrides[get_engine] = lambda: engine
    with TestClient(app) as client:
        r = client.get("/api/v1/health", headers={"X-Request-ID": "test-123"})
    engine.dispose()
    body = r.json()
    if body["checks"]["redis"]["status"] != "ok":
        import pytest

        pytest.skip("redis unavailable")
    assert r.status_code == 200 and body["status"] == "ok"
    assert body["checks"]["database"]["detail"].startswith("postgis")
    assert r.headers["X-Request-ID"] == "test-123"


def test_health_degraded_without_leaking_details():
    app = create_app()
    app.dependency_overrides[get_redis] = lambda: Redis(host="127.0.0.1", port=1, socket_connect_timeout=0.5)
    from app.core.database import get_engine

    app.dependency_overrides[get_engine] = lambda: make_engine("postgresql+pg8000://nobody:secret@127.0.0.1:1/none")
    with TestClient(app) as client:
        r = client.get("/api/v1/health")
    assert r.status_code == 503 and r.json()["status"] == "degraded"
    assert "secret" not in r.text and "nobody" not in r.text
    assert r.headers["X-Request-ID"]
