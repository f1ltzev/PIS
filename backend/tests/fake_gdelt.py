"""An in-memory GDELT file server for tests (httpx.MockTransport)."""
import hashlib
import io
import zipfile

import httpx

BASE = "https://gdelt.test/gdeltv2"


def zipped(name: str, text: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(name, text)
    return buf.getvalue()


class FakeGdelt:
    def __init__(self, latest: str):
        self.latest = latest
        self.files: dict[str, bytes] = {}  # slot -> GKG zip bytes
        self.named: dict[str, bytes] = {}  # full file name (events export, mentions) -> zip bytes
        self.fail: dict[str, list[int]] = {}  # slot -> status codes to return before succeeding
        self.wrong_md5 = False
        self.requests: list[str] = []

    def add(self, slot: str, rows: list[str]) -> None:
        self.files[slot] = zipped(f"{slot}.gkg.csv", "\n".join(rows) + "\n")

    def add_file(self, slot: str, suffix: str, rows: list[str]) -> None:
        """Events export (.export.CSV.zip) or mentions (.mentions.CSV.zip) for a slot."""
        self.named[f"{slot}{suffix}"] = zipped(f"{slot}{suffix.removesuffix('.zip')}", "\n".join(rows) + "\n")

    def _md5(self, body: bytes) -> str:
        return "0" * 32 if self.wrong_md5 else hashlib.md5(body).hexdigest()

    def handler(self, request: httpx.Request) -> httpx.Response:
        name = request.url.path.rsplit("/", 1)[-1]
        self.requests.append(name)
        if name == "lastupdate.txt":
            body = self.files.get(self.latest, b"")
            lines = [f"{len(body)} {self._md5(body)} {BASE}/{self.latest}.gkg.csv.zip"]
            lines += [f"{len(data)} {self._md5(data)} {BASE}/{fname}" for fname, data in self.named.items() if fname.startswith(self.latest)]
            return httpx.Response(200, text="\n".join(lines) + "\n")
        slot = name[:14]
        if self.fail.get(slot):
            return httpx.Response(self.fail[slot].pop(0))
        if name in self.named:
            return httpx.Response(200, content=self.named[name])
        if slot in self.files and name.endswith(".gkg.csv.zip"):
            return httpx.Response(200, content=self.files[slot])
        return httpx.Response(404)

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)
