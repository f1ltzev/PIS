"""Research queries without AI (plan, phase 6): parse a small query structure, retrieve stored
evidence for a geography and time range, and say plainly what was and was not found.

Parsing is deterministic. Words naming an event category (in English or Russian) select event
categories; the remaining words are matched as prefixes against article titles (the only text
PIS stores). No answer is generated: `answer` stays null until AI synthesis exists, and then
it will be built only from the evidence returned here.
"""
import re
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.orm import Session

TIME_RANGES = {"last_24_hours": 24, "last_7_days": 168, "last_30_days": 720}
MAX_TERMS = 8
_WORD = re.compile(r"[^\W_]{2,}", re.UNICODE)
_CYRILLIC = re.compile(r"[а-яё]", re.IGNORECASE)

# Word prefixes → event category. Prefixes so that "protests", "протестов" or "attacked" match.
CATEGORY_WORDS: dict[str, tuple[str, ...]] = {
    "conflict": ("conflict", "fight", "war", "attack", "clash", "battle", "violen", "shell", "airstrike", "bomb",
                 "конфликт", "бой", "бои", "войн", "атак", "удар", "обстрел", "столкнов", "насили", "взрыв"),
    "protest": ("protest", "rally", "rallies", "demonstrat", "протест", "митинг", "демонстрац", "забастов", "акци"),
    "coercion": ("arrest", "detain", "crackdown", "sanction", "repress", "арест", "задерж", "репресс", "санкц"),
    "tension": ("threat", "tension", "mobiliz", "troop", "угроз", "напряж", "мобилиз", "войск"),
    "aid": ("aid", "humanitarian", "relief", "помощ", "гуманитар"),
}
# Title search terms used when a query names only categories (titles are mostly English).
CATEGORY_TITLE_TERMS = {
    "conflict": ("attack", "strike", "clash", "fighting", "killed", "war"),
    "protest": ("protest", "rally", "demonstration"),
    "coercion": ("arrest", "detained", "crackdown", "sanction"),
    "tension": ("threat", "tension", "troops"),
    "aid": ("aid", "humanitarian", "relief"),
}
STOPWORDS = {
    "the", "a", "an", "and", "or", "of", "in", "on", "at", "for", "to", "about", "what", "which", "are", "is", "was",
    "were", "latest", "last", "recent", "news", "events", "event", "happening", "there", "any", "with", "from", "by",
    "что", "как", "где", "какие", "какой", "есть", "ли", "в", "во", "на", "и", "или", "по", "о", "об", "за", "с", "со",
    "последние", "последний", "новости", "новость", "события", "событие", "происходит", "сейчас", "сегодня", "это",
}


@dataclass
class ParsedQuery:
    text: str
    terms: list[str] = field(default_factory=list)  # title search terms (prefixes)
    categories: list[str] = field(default_factory=list)
    cyrillic: bool = False

    def tsquery(self) -> str | None:
        """to_tsquery('simple', ...) text: all terms as prefixes; for a category-only query, any of its title words."""
        if self.terms:
            return " & ".join(f"{t}:*" for t in self.terms)
        words = sorted({w for c in self.categories for w in CATEGORY_TITLE_TERMS[c]})
        return " | ".join(f"{w}:*" for w in words) or None


def parse_query(q: str) -> ParsedQuery:
    words = [w.casefold().replace("ё", "е") for w in _WORD.findall(q)]
    parsed = ParsedQuery(text=q.strip(), cyrillic=bool(_CYRILLIC.search(q)))
    english_category_words: list[str] = []
    for w in words:
        if w in STOPWORDS:
            continue
        cats = [c for c, prefixes in CATEGORY_WORDS.items() if any(w.startswith(p) for p in prefixes)]
        if cats:
            parsed.categories += [c for c in cats if c not in parsed.categories]
            if w.isascii() and w not in english_category_words:
                english_category_words.append(w)
        elif w not in parsed.terms:
            parsed.terms.append(w)
    # With other words, English category words also narrow the title search ("airstrikes Afghanistan").
    # Russian ones would match almost no (mostly English) title, so they only select event categories.
    if parsed.terms:
        parsed.terms += english_category_words
    parsed.terms = parsed.terms[:MAX_TERMS]
    return parsed


def _geo_filter(kind: str, alias: str) -> str:
    col = {"country": "country_id", "region": "region_id", "city": "city_id"}.get(kind)
    return f"{alias}.{col} = :geo" if col else "TRUE"


def search_articles(s: Session, parsed: ParsedQuery, geo_kind: str, geo_id: str | None, since: datetime, limit: int) -> tuple[int, list[dict]]:
    """Articles whose title matches, mentioning the geography, newest first; syndicated copies collapsed."""
    tsq = parsed.tsquery()
    match = "to_tsvector('simple', coalesce(a.title, '')) @@ to_tsquery('simple', :tsq)" if tsq else "a.title IS NOT NULL"
    # An article belongs to a place when it mentions it, or when it is a source of an event located there.
    geo = "TRUE" if geo_kind == "planet" else f"""(
        EXISTS (SELECT 1 FROM article_locations l WHERE l.article_id = a.id AND {_geo_filter(geo_kind, 'l')})
        OR EXISTS (SELECT 1 FROM event_sources es JOIN events e ON e.id = es.event_id
                   WHERE es.article_id = a.id AND {_geo_filter(geo_kind, 'e')}))"""
    rows = s.execute(text(f"""
        WITH hits AS (
            SELECT a.id, a.title, a.url, a.language, a.provider_seen_at, a.published_at, a.source_id,
                   count(*) OVER w AS copies, row_number() OVER (w ORDER BY a.provider_seen_at DESC, a.id) AS rn
            FROM articles a
            WHERE a.provider_seen_at >= :since AND {match} AND {geo}
            WINDOW w AS (PARTITION BY coalesce(a.content_hash, a.id::text))
        )
        SELECT h.id::text AS id, h.title, h.url, src.domain, h.language, h.provider_seen_at AS seen_at, h.published_at,
               h.copies - 1 AS copies, count(*) OVER () AS total
        FROM hits h LEFT JOIN sources src ON src.id = h.source_id
        WHERE h.rn = 1
        ORDER BY h.provider_seen_at DESC, h.id
        LIMIT :lim"""), {"tsq": tsq, "geo": geo_id, "since": since, "lim": limit}).mappings().all()
    items = [dict(r) for r in rows]
    total = items[0]["total"] if items else 0
    for r in items:
        r.pop("total")
    return total, items


def search_events(s: Session, parsed: ParsedQuery, geo_kind: str, geo_id: str | None, since: datetime, limit: int) -> tuple[int, list[dict]]:
    """Events in the geography and window: of the named categories, and, when the query has other
    words, with at least one source title or the place name matching them. Most corroborated first."""
    where = ["e.last_seen_at >= :since", _geo_filter(geo_kind, "e")]
    p: dict = {"since": since, "geo": geo_id, "lim": limit}
    if parsed.categories:
        where.append("e.category = ANY(:cats)")
        p["cats"] = parsed.categories
    if parsed.terms:
        p["tsq"] = " & ".join(f"{t}:*" for t in parsed.terms)
        where.append("""(to_tsvector('simple', coalesce(e.location_name, '')) @@ to_tsquery('simple', :tsq)
            OR EXISTS (SELECT 1 FROM event_sources es JOIN articles a ON a.id = es.article_id
                       WHERE es.event_id = e.id AND to_tsvector('simple', coalesce(a.title, '')) @@ to_tsquery('simple', :tsq)))""")
    cond = " AND ".join(where)
    rows = s.execute(text(f"""
        SELECT e.id::text AS id, e.title, e.category, e.event_type, e.status, e.event_date, e.country_id, e.region_id,
               e.city_id, e.location_name, e.location_precision, e.n_articles, e.n_independent, e.first_seen_at, e.last_seen_at,
               count(*) OVER () AS total
        FROM events e WHERE {cond}
        ORDER BY e.n_independent DESC, e.last_seen_at DESC, e.id LIMIT :lim"""), p).mappings().all()
    items = [dict(r) for r in rows]
    total = items[0]["total"] if items else 0
    for r in items:
        r.pop("total")
    return total, items


def data_bounds(s: Session) -> tuple[datetime | None, datetime | None]:
    return s.execute(text("SELECT min(provider_seen_at), max(provider_seen_at) FROM articles WHERE provider_record_id IS NOT NULL")).one()


def limitations(parsed: ParsedQuery, n_articles: int, n_events: int, since: datetime, earliest: datetime | None) -> list[dict]:
    """What the evidence cannot show, as {code, message}: clients translate by code."""
    out = [("titles_only", "Only article titles and structured metadata are searched; PIS does not store article text."),
           ("automatic_coding", "Events come from GDELT automatic coding; type, place and actors can be wrong. "
                                "'corroborated' means at least two independent sites report it, not that it was verified.")]
    if earliest and earliest > since:
        out.append(("data_starts", f"Stored data starts at {earliest.isoformat(timespec='minutes')}; the requested range reaches further back."))
    if not parsed.terms and not parsed.categories:
        out.append(("no_terms", "The query has no searchable words: showing the latest records for the geography."))
    if parsed.cyrillic and parsed.terms:
        out.append(("literal_match", "Query words are matched literally against titles; most titles are in English, so Russian words match few articles."))
    if not n_articles:
        out.append(("no_articles", "No stored article matches the query in this geography and time range."))
    if not n_events:
        out.append(("no_events", "No stored event matches the query in this geography and time range."))
    return [{"code": c, "message": m} for c, m in out]


AI_LIMITATIONS = {
    "not_requested": ("no_ai", "No answer is generated unless requested. The evidence below is all there is."),
    "not_configured": ("ai_not_configured", "AI synthesis is not configured on this server (no model API key)."),
    "no_evidence": ("ai_no_evidence", "No AI answer: there is no evidence to summarise."),
    "failed": ("ai_failed", "The AI summary could not be produced; the evidence below is unchanged."),
    "unsupported": ("ai_unsupported", "The model's answer did not cite the evidence, so it is not shown; it was queued for review."),
    "generated": ("ai_summary", "The summary was written by an AI model from the listed headlines and events only. "
                                "It can still be wrong: check the cited sources."),
}


def ai_limitations(status: str, dropped: int) -> list[dict]:
    code, msg = AI_LIMITATIONS["generated" if status == "partial" else status]
    out = [{"code": code, "message": msg}]
    if dropped:
        out.append({"code": "ai_dropped", "message": f"{dropped} AI statement(s) without a valid source were removed and queued for review."})
    return out
