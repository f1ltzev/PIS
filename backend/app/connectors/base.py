"""Provider-independent connector contract.

A connector turns a provider's update stream into batches of normalized article records.
It does no database work: persistence, checkpoints and run bookkeeping belong to
app.services.ingestion, so every connector gets the same guarantees.
"""
from abc import ABC, abstractmethod
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


class ConnectorError(Exception):
    """The provider could not be read. The run stops; the checkpoint does not move past the failure."""


@dataclass(frozen=True, slots=True)
class NormalizedArticle:
    provider_record_id: str | None
    url: str
    url_hash: str
    domain: str | None
    title: str | None
    language: str | None
    published_at: datetime | None
    provider_seen_at: datetime | None
    content_hash: str | None
    raw_metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class Batch:
    """One unit of provider data, committed atomically together with its cursor."""

    cursor: str
    records: list[NormalizedArticle]
    fetched: int = 0  # records the provider returned
    rejected: int = 0  # records that failed validation
    missing: bool = False  # the provider has no data for this cursor (skipped, not an error)
    retrieved_at: datetime | None = None


class BaseConnector(ABC):
    provider: str
    feed: str | None = None
    source_type: str = "news_web"
    license_policy: str = "metadata_only"

    @abstractmethod
    def fetch_updates(self, checkpoint: str | None = None) -> Iterator[Batch]:
        """Yield batches after `checkpoint`, oldest first, bounded per run. Raise ConnectorError on failure."""

    @abstractmethod
    def normalize(self, record: Any) -> NormalizedArticle | None:
        """Map one provider record to the internal schema, or None when it is not a usable article."""
