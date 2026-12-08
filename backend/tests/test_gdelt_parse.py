from datetime import UTC, datetime

import pytest

from app.connectors.gdelt.gkg import normalize_row as _normalize_row, parse_locations, split_rows
from app.connectors.gdelt.slots import parse_lastupdate, parse_slot, slot_range


def normalize_row(row, feed):
    return _normalize_row(row.split("\t") if isinstance(row, str) else row, feed)


def test_normalize_row_fields(gkg_row):
    a = normalize_row(gkg_row(1, title="Tom &amp; Jerry   return"), "english")
    assert a.provider_record_id == "20261208070000-1"
    assert a.url == "https://example.org/news/1"
    assert a.title == "Tom & Jerry return"
    assert a.language == "eng"
    assert a.domain == "example.org"
    assert a.published_at is None  # GKG has no publication time; nothing is invented
    assert a.provider_seen_at == datetime(2026, 12, 8, 7, tzinfo=UTC)
    assert len(a.url_hash) == 64 and a.content_hash
    assert a.raw_metadata["themes"] == ["TAX_A", "TAX_B"]
    assert a.raw_metadata["tone"] == -1.5


def test_translation_language(gkg_row):
    assert normalize_row(gkg_row(1, translation="srclc:rus;eng:GT-RUS 1.0"), "translation").language == "rus"
    assert normalize_row(gkg_row(1), "translation").language is None


def test_rejects_unusable_rows(gkg_row):
    assert normalize_row(gkg_row(1, collection="2"), "english") is None  # not a web document
    assert normalize_row(gkg_row(1, url="not-a-url"), "english") is None
    assert normalize_row(gkg_row(1).split("\t")[:20], "english") is None  # malformed
    assert normalize_row(gkg_row(1, title=None), "english").title is None  # no title is allowed


def test_locations_keep_precision():
    locs = parse_locations("1#Ukraine#UP#UP##49#32#UP#10;4#Kyiv, Kyiv, Ukraine#UP#UP12#0#50.43#30.52#-1044367#80;1#Ukraine#UP#UP##49#32#UP#90")
    assert [(l["precision"], l["name"]) for l in locs] == [("country", "Ukraine"), ("city", "Kyiv, Kyiv, Ukraine")]
    assert locs[1]["lat"] == 50.43 and locs[1]["fips"] == "UP"


def test_split_rows_skips_blank_lines(gkg_row):
    assert len(split_rows(gkg_row(1) + "\n\n" + gkg_row(2) + "\n")) == 2


def test_slots():
    assert slot_range(parse_slot("20261208064500"), parse_slot("20261208071500")) == ["20261208064500", "20261208070000", "20261208071500"]
    with pytest.raises(ValueError):
        parse_slot("20261208070700")
    with pytest.raises(ValueError):
        parse_slot("2026")


def test_parse_lastupdate():
    listing = (
        "100 aaa http://data.gdeltproject.org/gdeltv2/20261208070000.export.CSV.zip\n"
        "200 BBB http://data.gdeltproject.org/gdeltv2/20261208070000.gkg.csv.zip\n"
    )
    assert parse_lastupdate(listing, ".gkg.csv.zip") == ("20261208070000", "http://data.gdeltproject.org/gdeltv2/20261208070000.gkg.csv.zip", "bbb")
    with pytest.raises(ValueError):
        parse_lastupdate(listing, ".translation.gkg.csv.zip")
