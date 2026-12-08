"""Short-lived JSON cache in Redis. A cache failure never fails the request."""
import json
import logging
from collections.abc import Callable
from typing import Any

from redis import Redis

log = logging.getLogger(__name__)


def cached(redis: Redis, key: str, ttl: int, compute: Callable[[], Any]) -> Any:
    try:
        hit = redis.get(key)
        if hit is not None:
            return json.loads(hit)
    except Exception as exc:  # noqa: BLE001
        log.warning("cache read failed", extra={"error": type(exc).__name__})
    value = compute()
    try:
        redis.set(key, json.dumps(value, default=str), ex=ttl)
    except Exception as exc:  # noqa: BLE001
        log.warning("cache write failed", extra={"error": type(exc).__name__})
    return value
