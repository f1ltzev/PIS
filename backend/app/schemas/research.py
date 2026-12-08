from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from app.schemas.events import EventItem


class Geography(BaseModel):
    type: Literal["planet", "country", "region", "city"] = "planet"
    id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9+?_-]{1,32}$")
    # Required for region and city: the map IDs are only unique within a country.
    country_id: str | None = Field(default=None, pattern=r"^[A-Z0-9]{3}$")

    @model_validator(mode="after")
    def _check(self):
        if self.type != "planet" and not self.id:
            raise ValueError("id is required unless type is planet")
        if self.type in ("region", "city") and not self.country_id:
            raise ValueError("country_id is required for region and city")
        if self.type == "country":
            self.country_id = self.id
        return self


class ResearchRequest(BaseModel):
    query: str = Field(min_length=2, max_length=200)
    geography: Geography = Geography()
    time_range: Literal["last_24_hours", "last_7_days", "last_30_days"] = "last_7_days"
    language: Literal["en", "ru"] | None = None  # interface language; does not filter sources
    limit: int = Field(default=10, ge=1, le=25)
    # Opt-in: the model is called only when the user asks for a summary.
    synthesize: bool = False


class ParsedOut(BaseModel):
    terms: list[str]
    categories: list[str]


class Coverage(BaseModel):
    since: datetime
    until: datetime
    # Stored data bounds (article processing times), whatever the requested range.
    data_from: datetime | None
    data_until: datetime | None


class ArticleEvidence(BaseModel):
    id: str
    title: str | None
    url: str
    domain: str | None
    language: str | None
    seen_at: datetime | None
    published_at: datetime | None
    copies: int


class Evidence(BaseModel):
    articles: list[ArticleEvidence]
    articles_total: int
    events: list[EventItem]
    events_total: int


class Limitation(BaseModel):
    code: str
    message: str


class FindingSource(BaseModel):
    label: str
    kind: Literal["article", "event"]
    id: str


class Finding(BaseModel):
    text: str
    sources: list[FindingSource]


class SynthesisInfo(BaseModel):
    provider: str
    model: str
    prompt_version: str
    evidence_version: str
    evidence_items: int
    cached: bool
    dropped_findings: int
    input_tokens: int | None
    output_tokens: int | None


AnswerStatus = Literal["not_requested", "not_configured", "no_evidence", "generated", "partial", "unsupported", "failed"]


class ResearchResponse(BaseModel):
    request_id: str | None
    generated_at: datetime
    query: str
    parsed: ParsedOut
    geography: Geography
    time_range: str
    coverage: Coverage
    # AI synthesis (opt-in): built only from `evidence`; labels [A1]/[E1] refer to
    # evidence.articles[i-1] / evidence.events[i-1].
    answer: str | None = None
    answer_status: AnswerStatus = "not_requested"
    findings: list[Finding] = []
    uncertainty: str | None = None
    missing: str | None = None
    synthesis: SynthesisInfo | None = None
    related_event_ids: list[str]
    evidence: Evidence
    limitations: list[Limitation]
