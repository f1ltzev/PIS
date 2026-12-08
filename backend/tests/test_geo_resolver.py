from app.services.geo_resolver import GeoIndex, norm_name

# A tiny geography: Ukraine with two regions; UP13 is ambiguous on purpose.
INDEX = GeoIndex(
    countries={"UKR": ["UP"], "USA": ["US"]},
    regions=[("UKR-4826", "UKR", ["UP12"]), ("UKR-321", "UKR", ["UP13"]), ("UKR-999", "UKR", ["UP13"]), ("USA-3536", "USA", ["US48", "USTX"])],
    cities=[("1159151495", "UKR", "UKR-4826", ["Kyiv", "Kiev", "Киев"], 50.4353, 30.5147),
            ("42", "USA", "USA-3536", ["Houston"], 29.76, -95.37)],
)


def loc(precision, name, fips, adm1=None, lat=None, lon=None):
    return {"precision": precision, "name": name, "fips": fips, "adm1": adm1, "lat": lat, "lon": lon}


def test_country_mention_has_no_point():
    r = INDEX.resolve(loc("country", "Ukraine", "UP", "UP", 49.0, 32.0))
    assert (r.country_id, r.region_id, r.city_id, r.point) == ("UKR", None, None, None)


def test_city_matched_by_name_and_distance():
    r = INDEX.resolve(loc("city", "Kyiv, Kyyiv, Misto, Ukraine", "UP", "UP12", 50.45, 30.52))
    assert (r.country_id, r.region_id, r.city_id) == ("UKR", "UKR-4826", "1159151495")
    assert r.point == (30.52, 50.45)


def test_same_name_far_away_is_not_matched():
    r = INDEX.resolve(loc("city", "Kyiv, Somewhere", "UP", None, 48.0, 25.0))
    assert r.city_id is None and r.region_id is None
    assert r.point == (25.0, 48.0)  # the provider's city-level point is kept, unmatched


def test_nearby_different_name_is_not_matched():
    r = INDEX.resolve(loc("city", "Brovary, Kyiv Oblast, Ukraine", "UP", None, 50.51, 30.79))
    assert r.city_id is None


def test_ambiguous_region_code_is_not_guessed():
    assert INDEX.resolve(loc("admin1", "Kyiv Oblast", "UP", "UP13")).region_id is None
    assert INDEX.resolve(loc("admin1", "Kyiv", "UP", "UP12")).region_id == "UKR-4826"


def test_us_postal_state_codes():
    r = INDEX.resolve(loc("city", "Houston, Texas, United States", "US", "USTX", 29.76, -95.36))
    assert (r.region_id, r.city_id) == ("USA-3536", "42")


def test_unknown_country_code():
    r = INDEX.resolve(loc("country", "Netherlands Antilles", "NT"))
    assert r.country_id is None


def test_norm_name():
    assert norm_name("Kyiv, Kyyiv") == "kyiv kyyiv"
    assert norm_name("Ōsaka") == "osaka"
    assert norm_name("Ёлки") == "елки"
