import pytest

from app.services.normalize import clean_text, normalize_url, title_hash


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("HTTPS://Example.ORG/a/b/?utm_source=x&id=7#frag", "https://example.org/a/b?id=7"),
        ("https://example.org:443/", "https://example.org/"),
        ("http://example.org:8080/x", "http://example.org:8080/x"),
        ("https://example.org/x?fbclid=1&gclid=2", "https://example.org/x"),
        ("https://www.example.org/x", "https://www.example.org/x"),  # www is kept on purpose
        ("  https://example.org/x  ", "https://example.org/x"),
    ],
)
def test_normalize_url(url, expected):
    assert normalize_url(url) == expected


@pytest.mark.parametrize("url", ["ftp://example.org/x", "javascript:alert(1)", "not a url", "https://", "https://example.org:99999/"])
def test_normalize_url_rejects(url):
    assert normalize_url(url) is None


def test_title_hash_ignores_case_and_spacing():
    assert title_hash(clean_text("Same  Headline ")) == title_hash(clean_text("same headline"))
    assert title_hash(None) is None


def test_clean_text_limits_and_empties():
    assert clean_text("   ") is None
    assert clean_text("a" * 2000) == "a" * 1000
