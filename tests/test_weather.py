"""Offline deterministic API tests for skycast-weather-api."""

from pathlib import Path
import re

import httpx
import pytest
from fastapi.testclient import TestClient

from main import WeatherDB, create_app
from weather_client import OpenMeteoClient, c_to_f


def sample_forecast_payload() -> dict:
    return {
        "timezone": "Asia/Kolkata",
        "current": {
            "temperature_2m": 25.0,
            "apparent_temperature": 26.2,
            "relative_humidity_2m": 62,
            "wind_speed_10m": 12.4,
            "weather_code": 2,
            "is_day": 1,
        },
        "hourly": {
            "time": [f"2026-03-01T{h:02d}:00" for h in range(24)],
            "temperature_2m": [20.0 + (h % 6) for h in range(24)],
            "weather_code": [2 for _ in range(24)],
        },
        "daily": {
            "time": [f"2026-03-0{d}" for d in range(1, 8)],
            "weather_code": [0, 1, 2, 61, 3, 1, 0],
            "temperature_2m_max": [28.0, 27.5, 26.0, 24.5, 26.5, 28.0, 29.0],
            "temperature_2m_min": [18.0, 18.5, 17.5, 17.0, 17.5, 18.0, 18.5],
            "uv_index_max": [7.2, 6.8, 5.5, 3.2, 5.9, 7.0, 7.5],
        },
    }


def make_client(tmp_path: Path, handler, clock_ref=None):
    now = clock_ref or [1000.0]
    transport = httpx.MockTransport(handler)
    weather_client = OpenMeteoClient(transport=transport, clock=lambda: now[0])
    db = WeatherDB(tmp_path / "weather.db")
    app = create_app(db=db, weather_client=weather_client)
    return TestClient(app), now


def test_serves_ui_and_seeded_favorites(tmp_path: Path):
    client, _ = make_client(tmp_path, lambda req: httpx.Response(200, json={}))
    home = client.get("/")
    assert home.status_code == 200
    assert "SkyCast Weather" in home.text

    favs = client.get("/api/favorites")
    assert favs.status_code == 200
    items = favs.json()["favorites"]
    assert len(items) == 3
    assert any(item["name"] == "Bengaluru" for item in items)


def test_static_html_js_ids_and_xss_hygiene():
    static_dir = Path(__file__).resolve().parent.parent / "static"
    html = (static_dir / "index.html").read_text(encoding="utf-8")
    js = (static_dir / "app.js").read_text(encoding="utf-8")

    html_ids = set(re.findall(r'\bid="([^"]+)"', html))
    js_ids = set(re.findall(r'getElementById\("([^"]+)"\)', js))
    assert not (js_ids - html_ids), f"Missing HTML IDs: {js_ids - html_ids}"

    # Verify innerHTML is only ever cleared to empty string
    for match in re.findall(r'\.innerHTML\s*=\s*([^\n;]+)', js):
        assert match.strip() == '""'


def test_rejects_nan_inf_and_out_of_range_coordinates(tmp_path: Path):
    client, _ = make_client(tmp_path, lambda req: httpx.Response(200, json={}))

    # Query param checks
    for bad_qs in [
        "lat=nan&lon=77.5",
        "lat=inf&lon=77.5",
        "lat=-inf&lon=77.5",
        "lat=91&lon=77.5",
        "lat=12.9&lon=-181",
    ]:
        resp = client.get(f"/api/forecast?{bad_qs}")
        assert resp.status_code == 422

    # Body checks
    for bad_lat, bad_lon in [(91.0, 10.0), (-91.0, 10.0), (12.0, 181.0)]:
        resp = client.post(
            "/api/favorites",
            json={"name": "Bad", "country": "X", "lat": bad_lat, "lon": bad_lon},
        )
        assert resp.status_code == 422

    # Raw JSON NaN string rejected cleanly
    raw_nan = client.post(
        "/api/favorites",
        content='{"name":"Bad","country":"X","lat":NaN,"lon":10.0}',
        headers={"Content-Type": "application/json"},
    )
    assert raw_nan.status_code == 422


def test_geocode_and_forecast_caching_and_unit_conversion(tmp_path: Path):
    calls = {"geocode": 0, "forecast": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if "geocoding-api.open-meteo.com" in str(request.url):
            calls["geocode"] += 1
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "name": "Bengaluru",
                            "country": "India",
                            "admin1": "Karnataka",
                            "latitude": 12.9719,
                            "longitude": 77.5937,
                        }
                    ]
                },
            )
        calls["forecast"] += 1
        return httpx.Response(200, json=sample_forecast_payload())

    client, clock_ref = make_client(tmp_path, handler)

    # Geocode search + cache hit
    g1 = client.get("/api/geocode?q=Bengaluru&limit=5")
    assert g1.status_code == 200
    assert g1.json()["results"][0]["name"] == "Bengaluru"
    assert g1.json()["cached"] is False

    g2 = client.get("/api/geocode?q=bengaluru&limit=5")
    assert g2.status_code == 200
    assert g2.json()["cached"] is True
    assert calls["geocode"] == 1

    # Forecast in Celsius -> cached on slightly shifted coord rounding to same 3 decimals
    f1 = client.get("/api/forecast?lat=12.9719&lon=77.5937&units=celsius")
    assert f1.status_code == 200
    d1 = f1.json()
    assert d1["cached"] is False
    assert d1["units"] == "celsius"
    assert d1["current"]["temperature"] == 25.0
    assert d1["current"]["condition"] == "Partly cloudy"
    assert d1["current"]["icon"] == "partly_cloudy"
    assert len(d1["hourly"]) == 24
    assert len(d1["daily"]) == 7

    # Pure-Python conversion to Fahrenheit uses cached Celsius entry without second HTTP call
    f2 = client.get("/api/forecast?lat=12.9721&lon=77.5941&units=fahrenheit")
    assert f2.status_code == 200
    d2 = f2.json()
    assert d2["cached"] is True
    assert d2["units"] == "fahrenheit"
    assert d2["current"]["temperature"] == c_to_f(25.0)
    assert calls["forecast"] == 1

    # Advance clock past 10m TTL -> triggers fresh upstream request
    clock_ref[0] += 601.0
    f3 = client.get("/api/forecast?lat=12.9719&lon=77.5937&units=celsius")
    assert f3.status_code == 200
    assert f3.json()["cached"] is False
    assert calls["forecast"] == 2


def test_upstream_error_mapping_and_no_redirects(tmp_path: Path):
    def redirect_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "http://169.254.169.254/"})

    c_redir, _ = make_client(tmp_path / "r", redirect_handler)
    assert c_redir.get("/api/forecast?lat=12.9&lon=77.5").status_code == 502

    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    c_to, _ = make_client(tmp_path / "t", timeout_handler)
    assert c_to.get("/api/forecast?lat=12.9&lon=77.5").status_code == 504

    def rate_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"error": True})

    c_429, _ = make_client(tmp_path / "l", rate_handler)
    assert c_429.get("/api/forecast?lat=12.9&lon=77.5").status_code == 429

    def bad_json_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>broken</html>")

    c_bad, _ = make_client(tmp_path / "b", bad_json_handler)
    assert c_bad.get("/api/forecast?lat=12.9&lon=77.5").status_code == 502


def test_favorites_crud_and_duplicate_conflict(tmp_path: Path):
    client, _ = make_client(tmp_path, lambda req: httpx.Response(200, json={}))

    created = client.post(
        "/api/favorites",
        json={"name": "Pune", "country": "India", "admin1": "Maharashtra", "lat": 18.5204, "lon": 73.8567},
    )
    assert created.status_code == 201
    fav_id = created.json()["id"]

    # Near-identical coordinate triggers 409 Conflict via normalized location_key
    dup = client.post(
        "/api/favorites",
        json={"name": "Pune Duplicate", "country": "India", "lat": 18.52044, "lon": 73.85674},
    )
    assert dup.status_code == 409

    deleted = client.delete(f"/api/favorites/{fav_id}")
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True

    missing = client.delete(f"/api/favorites/{fav_id}")
    assert missing.status_code == 404
