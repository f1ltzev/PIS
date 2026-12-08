"""HTTP access to GDELT update files: timeouts, bounded retries, size limits, integrity checks."""
import hashlib
import io
import logging
import time
import zipfile
from collections.abc import Callable

import httpx

from app.connectors.base import ConnectorError
from app.core.config import Settings

log = logging.getLogger(__name__)
RETRY_STATUS = {429, 500, 502, 503, 504}


class GdeltHttp:
    def __init__(self, settings: Settings, transport: httpx.BaseTransport | None = None, sleep: Callable[[float], None] = time.sleep):
        self.s = settings
        self.sleep = sleep
        self.client = httpx.Client(
            timeout=httpx.Timeout(settings.gdelt_timeout_s, connect=10.0),
            headers={"User-Agent": settings.http_user_agent},
            follow_redirects=True,
            transport=transport,
        )

    def close(self) -> None:
        self.client.close()

    def _get(self, url: str, max_bytes: int) -> bytes | None:
        """Body bytes; None for 404 (no file for this slot). Retries transient failures."""
        last = "no attempt"
        for attempt in range(1, self.s.gdelt_max_attempts + 1):
            try:
                with self.client.stream("GET", url) as r:
                    if r.status_code == 404:
                        return None
                    if r.status_code in RETRY_STATUS:
                        last = f"HTTP {r.status_code}"
                        delay = _retry_after(r) or 2**attempt
                    elif r.status_code >= 400:
                        raise ConnectorError(f"HTTP {r.status_code} for {url}")
                    else:
                        buf = bytearray()
                        for chunk in r.iter_bytes():
                            buf += chunk
                            if len(buf) > max_bytes:
                                raise ConnectorError(f"response larger than {max_bytes} bytes: {url}")
                        return bytes(buf)
            except httpx.TransportError as exc:
                last = type(exc).__name__
                delay = 2**attempt
            if attempt < self.s.gdelt_max_attempts:
                log.warning("gdelt request retry", extra={"url": url, "attempt": attempt, "reason": last})
                self.sleep(min(delay, 30))
        raise ConnectorError(f"{url}: gave up after {self.s.gdelt_max_attempts} attempts ({last})")

    def get_text(self, url: str) -> str:
        body = self._get(url, 1 << 20)
        if body is None:
            raise ConnectorError(f"not found: {url}")
        return body.decode("utf-8", "replace")

    def get_zipped_csv(self, url: str, md5: str | None = None) -> str | None:
        """Download a single-file zip and return its text; None if the provider has no such file."""
        body = self._get(url, self.s.gdelt_max_download_mb << 20)
        if body is None:
            return None
        if md5 and hashlib.md5(body).hexdigest() != md5:
            raise ConnectorError(f"checksum mismatch: {url}")
        try:
            with zipfile.ZipFile(io.BytesIO(body)) as zf:
                members = zf.infolist()
                if len(members) != 1:
                    raise ConnectorError(f"expected one file in {url}, found {len(members)}")
                if members[0].file_size > self.s.gdelt_max_unzipped_mb << 20:
                    raise ConnectorError(f"unzipped size over limit: {url}")
                return zf.read(members[0]).decode("utf-8", "replace")
        except zipfile.BadZipFile as exc:
            raise ConnectorError(f"corrupt zip: {url}") from exc


def _retry_after(r: httpx.Response) -> float | None:
    try:
        return float(r.headers.get("retry-after", ""))
    except ValueError:
        return None
