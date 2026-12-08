"""URL and text normalization used for deduplication."""
import hashlib
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

# Query parameters that only track the visitor and never change the document.
TRACKING_PARAMS = {"fbclid", "gclid", "dclid", "msclkid", "yclid", "mc_cid", "mc_eid", "igshid", "ocid", "cmpid", "_ga"}
_DEFAULT_PORTS = {"http": 80, "https": 443}
_SPACE = re.compile(r"\s+")


def normalize_url(url: str) -> str | None:
    """Canonical form for deduplication, or None if it is not an http(s) URL.

    Lower-cases scheme and host, drops default ports, fragments, tracking parameters and a
    trailing slash. Conservative on purpose: "www." and the remaining query are kept, since
    some sites serve different documents with and without them.
    """
    try:
        parts = urlsplit(url.strip())
        port = parts.port
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").rstrip(".")
    if scheme not in _DEFAULT_PORTS or not host:
        return None
    netloc = host if port in (None, _DEFAULT_PORTS[scheme]) else f"{host}:{port}"
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not k.lower().startswith("utm_") and k.lower() not in TRACKING_PARAMS]
    path = parts.path or "/"
    if len(path) > 1:
        path = path.rstrip("/") or "/"
    return urlunsplit((scheme, netloc, path, urlencode(query, doseq=True), ""))


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def clean_text(text: str | None, limit: int = 1000) -> str | None:
    if not text:
        return None
    text = _SPACE.sub(" ", text).strip()
    return text[:limit] or None


def title_hash(title: str | None) -> str | None:
    """Same headline → same hash, regardless of case and spacing. Groups syndicated copies."""
    return sha256(title.casefold()) if title else None
