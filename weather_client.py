"""Open-Meteo HTTP client, WMO code mapper, and bounded TTL cache for SkyCast Weather."""

from __future__ import annotations

import copy
import threading
import time
from collections.abc import Callable
from typing import Any

import httpx

GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"

WMO_CODES: dict[int, tuple[str, str]] = {
    0: ("Clear sky", "sun"),
    1: ("Mainly clear", "partly_cloudy"),
    2: ("Partly cloudy", "partly_cloudy"),
    3: ("Overcast", "cloud"),
    45: ("Fog", "fog"),
    48: ("Depositing rime fog", "fog"),
    51: ("Light drizzle", "rain"),
    53: ("Moderate drizzle", "rain"),
    55: ("Dense drizzle", "rain"),
    61: ("Slight rain", "rain"),
    63: ("Moderate rain", "rain"),
    65: ("Heavy rain", "rain"),
    71: ("Slight snow", "snow"),
    73: ("Moderate snow", "snow"),
    75: ("Heavy snow", "snow"),
    80: ("Rain showers", "rain"),
    81: ("Moderate rain showers", "rain"),
    82: ("Violent rain showers", "rain"),
    95: ("Thunderstorm", "storm"),
    96: ("Thunderstorm with hail", "storm"),
    99: ("Severe thunderstorm", "storm"),
}


class UpstreamTimeoutError(Exception):
    """Raised when Open-Meteo times out."""


class UpstreamRateLimitError(Exception):
    """Raised when Open-Meteo returns 429."""


class UpstreamBadGatewayError(Exception):
    """Raised on upstream connectivity errors, redirects, or malformed payloads."""


def c_to_f(celsius: float) -> float:
    """Convert Celsius to Fahrenheit rounded to 1 decimal place."""
    return round((celsius * 9.0 / 5.0) + 32.0, 1)


def describe_wmo(code: int | None) -> tuple[str, str]:
    """Map WMO weather code to (label, static_icon_key)."""
    if code is None:
        return ("Unknown", "cloud")
    return WMO_CODES.get(int(code), ("Variable conditions", "cloud"))


class TTLCache:
    """Thread-safe bounded in-memory cache with TTL expiration."""

    def __init__(
        self, max_entries: int = 128, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self.max_entries = max_entries
        self.clock = clock
        self._lock = threading.Lock()
        self._entries: dict[Any, tuple[float, Any]] = {}

    def get(self, key: Any) -> Any | None:
        now = self.clock()
        with self._lock:
            item = self._entries.get(key)
            if item is None:
                return None
            expires_at, value = item
            if now >= expires_at:
                del self._entries[key]
                return None
            return copy.deepcopy(value)

    def set(self, key: Any, value: Any, ttl_seconds: float) -> None:
        now = self.clock()
        with self._lock:
            expired = [k for k, (exp, _) in self._entries.items() if now >= exp]
            for k in expired:
                del self._entries[k]
            if key not in self._entries and len(self._entries) >= self.max_entries:
                oldest_key = next(iter(self._entries))
                del self._entries[oldest_key]
            self._entries[key] = (now + ttl_seconds, copy.deepcopy(value))


class OpenMeteoClient:
    """Thread-safe client for Open-Meteo geocoding and weather forecasts."""

    def __init__(
        self,
        transport: httpx.BaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._clock = clock
        self._cache = TTLCache(max_entries=128, clock=clock)
        self._http = httpx.Client(
            timeout=httpx.Timeout(connect=3.0, read=7.0, write=5.0, pool=5.0),
            follow_redirects=False,
            transport=transport,
            headers={"User-Agent": "skycast-weather-api/1.0 (Beginner Foundation)"},
        )

    def close(self) -> None:
        self._http.close()

    def _get_json(self, url: str, params: dict[str, Any]) -> dict[str, Any]:
        try:
            resp = self._http.get(url, params=params)
        except httpx.TimeoutException as exc:
            raise UpstreamTimeoutError("Weather service timed out.") from exc
        except httpx.HTTPError as exc:
            raise UpstreamBadGatewayError("Could not reach weather service.") from exc

        if resp.status_code == 429:
            raise UpstreamRateLimitError("Weather service rate limit exceeded.")
        if 300 <= resp.status_code < 400:
            raise UpstreamBadGatewayError("Unexpected redirect from weather service.")
        if resp.status_code != 200:
            raise UpstreamBadGatewayError(f"Weather service returned status {resp.status_code}.")

        try:
            data = resp.json()
        except ValueError as exc:
            raise UpstreamBadGatewayError("Weather service returned invalid JSON.") from exc

        if not isinstance(data, dict):
            raise UpstreamBadGatewayError("Weather service returned unexpected payload.")
        return data

    def search_locations(self, query: str, limit: int = 5) -> dict[str, Any]:
        cleaned = query.strip()
        cache_key = ("geocode", cleaned.lower(), limit)
        cached = self._cache.get(cache_key)
        if cached is not None:
            return {"results": cached, "count": len(cached), "cached": True}

        raw = self._get_json(
            GEOCODE_URL,
            {"name": cleaned, "count": limit, "language": "en", "format": "json"},
        )
        raw_results = raw.get("results") or []
        results: list[dict[str, Any]] = []
        for item in raw_results:
            lat = item.get("latitude")
            lon = item.get("longitude")
            name = item.get("name")
            if lat is None or lon is None or not name:
                continue
            results.append(
                {
                    "name": str(name),
                    "country": str(item.get("country") or ""),
                    "admin1": str(item.get("admin1") or ""),
                    "lat": round(float(lat), 4),
                    "lon": round(float(lon), 4),
                }
            )
        self._cache.set(cache_key, results, ttl_seconds=1800.0)
        return {"results": results, "count": len(results), "cached": False}

