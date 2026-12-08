from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Environment-based configuration. Values come from the process environment or backend/.env."""

    model_config = SettingsConfigDict(env_file=BACKEND_DIR / ".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "PIS backend"
    app_version: str = "0.1.0"
    app_env: str = "development"
    log_level: str = "INFO"

    database_url: str = "postgresql+pg8000://pis:change_me@127.0.0.1:5432/pis"
    test_database_url: str | None = None
    redis_url: str = "redis://127.0.0.1:6379/0"

    # Generic client name: no personal contact details are sent to providers.
    http_user_agent: str = "PIS-local-dev/0.1"

    gdelt_enabled: bool = True
    gdelt_base_url: str = "https://data.gdeltproject.org/gdeltv2"
    gdelt_timeout_s: float = Field(60.0, gt=0, le=300)
    gdelt_max_attempts: int = Field(3, ge=1, le=6)
    # 15-minute slots per run, so one run does a bounded amount of work.
    gdelt_max_slots_per_run: int = Field(8, ge=1, le=96)
    gdelt_max_download_mb: int = Field(64, ge=1, le=512)
    gdelt_max_unzipped_mb: int = Field(256, ge=1, le=2048)

    # AI synthesis (phase 7). Without a key the research endpoint returns evidence only.
    # The key stays on the backend: it is never logged or returned.
    # Natural-hazard feeds (plan v1.1 release A). Public, no key.
    hazards_enabled: bool = True
    hazard_timeout_s: float = Field(30.0, gt=0, le=300)
    hazard_max_attempts: int = Field(2, ge=1, le=6)
    usgs_feed_url: str = "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/2.5_day.geojson"
    gdacs_rss_url: str = "https://www.gdacs.org/xml/rss.xml"
    eonet_events_url: str = "https://eonet.gsfc.nasa.gov/api/v3/events?status=all&days=14&limit=500"
    anthropic_api_key: SecretStr | None = None
    anthropic_base_url: str = "https://api.anthropic.com"
    anthropic_model: str = "claude-sonnet-5-5"
    llm_timeout_s: float = Field(60.0, gt=0, le=300)
    llm_max_tokens: int = Field(1500, ge=200, le=8000)
    # Synthesis results are cached by evidence-set version for this long.
    llm_cache_ttl_s: int = Field(24 * 3600, ge=60)


@lru_cache
def get_settings() -> Settings:
    return Settings()
