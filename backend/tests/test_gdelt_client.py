import pytest

from app.connectors.base import ConnectorError
from app.connectors.gdelt.client import GdeltHttp
from app.connectors.gdelt.connector import GdeltGkgConnector
from app.core.config import Settings
from tests.fake_gdelt import BASE, FakeGdelt


def make(fake: FakeGdelt, **over) -> GdeltGkgConnector:
    settings = Settings(gdelt_base_url=BASE, gdelt_max_attempts=3, **over)
    http = GdeltHttp(settings, transport=fake.transport(), sleep=lambda s: None)
    return GdeltGkgConnector(settings, http, "english")


def test_retries_transient_errors(gkg_row):
    fake = FakeGdelt("20261208070000")
    fake.add("20261208070000", [gkg_row(1)])
    fake.fail["20261208070000"] = [503, 429]
    [batch] = make(fake).fetch_updates()
    assert len(batch.records) == 1
    assert fake.requests.count("20261208070000.gkg.csv.zip") == 3


def test_gives_up_after_max_attempts(gkg_row):
    fake = FakeGdelt("20261208070000")
    fake.add("20261208070000", [gkg_row(1)])
    fake.fail["20261208070000"] = [503, 503, 503]
    with pytest.raises(ConnectorError, match="gave up"):
        list(make(fake).fetch_updates())


def test_missing_slot_is_skipped_not_failed(gkg_row):
    fake = FakeGdelt("20261208071500")
    fake.add("20261208071500", [gkg_row(1)])
    batches = list(make(fake).fetch_updates("20261208064500"))  # 070000 does not exist
    assert [(b.cursor, b.missing) for b in batches] == [("20261208070000", True), ("20261208071500", False)]


def test_checksum_mismatch_fails(gkg_row):
    fake = FakeGdelt("20261208070000")
    fake.add("20261208070000", [gkg_row(1)])
    fake.wrong_md5 = True
    with pytest.raises(ConnectorError, match="checksum"):
        list(make(fake).fetch_updates())


def test_corrupt_zip_fails():
    fake = FakeGdelt("20261208070000")
    fake.files["20261208070000"] = b"not a zip"
    fake.wrong_md5 = False
    conn = make(fake)
    conn.http.get_text = lambda url: f"1 {'0' * 32} {BASE}/20261208070000.gkg.csv.zip"  # skip MD5 so the zip check runs
    with pytest.raises(ConnectorError):
        list(conn.fetch_updates())


def test_download_size_limit(gkg_row):
    fake = FakeGdelt("20261208070000")
    fake.add("20261208070000", [gkg_row(i, title="x" * 900 + " {i}") for i in range(3000)])
    with pytest.raises(ConnectorError):
        list(make(fake, gdelt_max_unzipped_mb=1).fetch_updates())


def test_plan_is_bounded_and_resumes(gkg_row):
    fake = FakeGdelt("20261208090000")
    conn = make(fake, gdelt_max_slots_per_run=3)
    slots, latest, _ = conn.plan("20261208070000")
    assert slots == ["20261208071500", "20261208073000", "20261208074500"]
    assert conn.plan("20261208090000")[0] == []  # up to date
    conn.initial_slots = 2
    assert conn.plan(None)[0] == ["20261208084500", "20261208090000"]
