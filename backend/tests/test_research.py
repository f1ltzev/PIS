"""Research query without AI: parsing, retrieval with geography/time filters, honest empty results."""
from app.services.research import parse_query
from tests.test_events import api, geo, ingested  # noqa: F401 - fixtures


def test_parse_query():
    p = parse_query("What are the latest protests in Kyiv?")
    assert (p.terms, p.categories) == (["kyiv", "protests"], ["protest"])
    p = parse_query("протесты")  # Russian category word: selects events only, title search uses English words
    assert p.terms == [] and p.categories == ["protest"] and p.cyrillic
    assert "protest:*" in p.tsquery()
    assert parse_query("что происходит?").tsquery() is None
    assert parse_query("airstrikes Afghanistan").tsquery() == "afghanistan:* & airstrikes:*"


def ask(api, query, **geo_kw):
    body = {"query": query, "geography": geo_kw or {"type": "planet"}, "time_range": "last_24_hours"}
    r = api.post("/api/v1/research/query", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def test_country_query_returns_sources_with_times(api):
    d = ask(api, "strike Kyiv", type="country", id="UKR")
    assert d["answer"] is None and d["answer_status"] == "not_requested"
    [art] = d["evidence"]["articles"]
    assert art["title"] == "Strike on Kyiv" and art["url"] == "https://example.org/a" and art["seen_at"]
    assert d["evidence"]["events_total"] == 1 and d["related_event_ids"] == [d["evidence"]["events"][0]["id"]]
    assert d["request_id"] and d["coverage"]["since"] < d["coverage"]["until"]


def test_category_query_finds_events(api):
    d = ask(api, "protests", type="country", id="UKR")
    assert [e["category"] for e in d["evidence"]["events"]] == ["protest"]


def test_empty_results_are_reported(api):
    d = ask(api, "economy", type="country", id="UKR")
    assert d["evidence"]["articles_total"] == 0 and d["evidence"]["events_total"] == 0
    codes = [x["code"] for x in d["limitations"]]
    assert {"no_articles", "no_events", "no_ai", "titles_only"} <= set(codes)


def test_geography_validation(api):
    post = lambda body: api.post("/api/v1/research/query", json=body).status_code
    assert post({"query": "kyiv", "geography": {"type": "country", "id": "XYZ"}}) == 404
    assert post({"query": "kyiv", "geography": {"type": "region", "id": "UKR-322"}}) == 422  # needs country_id
    assert post({"query": "kyiv", "geography": {"type": "region", "id": "UKR-322", "country_id": "UKR"}}) == 200
    assert post({"query": "k", "geography": {"type": "planet"}}) == 422
    assert post({"query": "kyiv", "time_range": "forever"}) == 422
