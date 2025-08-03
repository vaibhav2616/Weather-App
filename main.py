"""FastAPI + SQLite backend for SkyCast Weather API."""

from __future__ import annotations

import sqlite3
import threading
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Query, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from weather_client import (
    OpenMeteoClient,
    UpstreamBadGatewayError,
    UpstreamRateLimitError,
    UpstreamTimeoutError,
)

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
DEFAULT_DB_PATH = BASE_DIR / "data" / "weather.db"

Units = Literal["celsius", "fahrenheit"]

SEED_FAVORITES: list[tuple[str, str, str, float, float]] = [
    ("Bengaluru", "India", "Karnataka", 12.9719, 77.5937),
    ("London", "United Kingdom", "England", 51.5085, -0.1257),
    ("Tokyo", "Japan", "Tokyo", 35.6895, 139.6917),
]


def make_location_key(lat: float, lon: float) -> str:
    """Canonicalize coordinates to 3 decimals (~110m) for duplicate detection."""
    return f"{round(float(lat), 3):.3f},{round(float(lon), 3):.3f}"


class FavoriteCreate(BaseModel):
    """Validated request body for pinning a favorite city."""

    name: str = Field(..., max_length=80)
    country: str = Field(default="", max_length=80)
    admin1: str = Field(default="", max_length=80)
    lat: float = Field(..., ge=-90.0, le=90.0, allow_inf_nan=False)
    lon: float = Field(..., ge=-180.0, le=180.0, allow_inf_nan=False)

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("City name cannot be empty.")
        return cleaned

    @field_validator("country", "admin1")
    @classmethod
    def clean_optional(cls, value: str) -> str:
        return value.strip()


class DuplicateFavoriteError(Exception):
    """Raised when a pinned city with the same location_key already exists."""


class WeatherDB:
    """SQLite storage for pinned favorite cities."""

    def __init__(self, db_path: Path = DEFAULT_DB_PATH) -> None:
        self.db_path = Path(db_path)
        self._lock = threading.Lock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS favorites (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        name TEXT NOT NULL,
                        country TEXT NOT NULL DEFAULT '',
                        admin1 TEXT NOT NULL DEFAULT '',
                        lat REAL NOT NULL CHECK (lat >= -90 AND lat <= 90),
                        lon REAL NOT NULL CHECK (lon >= -180 AND lon <= 180),
                        location_key TEXT NOT NULL UNIQUE,
                        created_at TEXT NOT NULL
                    )
                    """
                )
                count = conn.execute("SELECT COUNT(*) FROM favorites").fetchone()[0]
                if count == 0:
                    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                    conn.executemany(
                        """
                        INSERT INTO favorites (name, country, admin1, lat, lon, location_key, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        [
                            (n, c, a, lat, lon, make_location_key(lat, lon), now)
                            for (n, c, a, lat, lon) in SEED_FAVORITES
                        ],
                    )
                conn.commit()
            finally:
                conn.close()

    def list_favorites(self) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT id, name, country, admin1, lat, lon, location_key, created_at
                    FROM favorites
                    ORDER BY id ASC
                    """
                ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    def add_favorite(self, payload: FavoriteCreate) -> dict[str, Any]:
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        key = make_location_key(payload.lat, payload.lon)
        lat = round(float(payload.lat), 4)
        lon = round(float(payload.lon), 4)
        with self._lock:
            conn = self._connect()
            try:
                existing = conn.execute(
                    "SELECT 1 FROM favorites WHERE location_key = ?", (key,)
                ).fetchone()
                if existing:
                    raise DuplicateFavoriteError(f"'{payload.name}' is already pinned.")
                cur = conn.execute(
                    """
                    INSERT INTO favorites (name, country, admin1, lat, lon, location_key, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (payload.name, payload.country, payload.admin1, lat, lon, key, now),
                )
                conn.commit()
                row = conn.execute(
                    """
                    SELECT id, name, country, admin1, lat, lon, location_key, created_at
                    FROM favorites WHERE id = ?
                    """,
                    (cur.lastrowid,),
                ).fetchone()
                return dict(row)
            finally:
                conn.close()

    def delete_favorite(self, fav_id: int) -> bool:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM favorites WHERE id = ?", (fav_id,))
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()


def create_app(
    db: WeatherDB | None = None,
    weather_client: OpenMeteoClient | None = None,
) -> FastAPI:
    active_db = db or WeatherDB()
    owns_client = weather_client is None
    active_client = weather_client or OpenMeteoClient()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            yield
        finally:
            if owns_client:
                active_client.close()

    app = FastAPI(
        title="SkyCast Weather API",
        description="Beginner Foundation Level 6: Open-Meteo proxy, caching, unit conversion & SQLite favorites.",
        version="1.0.0",
        lifespan=lifespan,
    )

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        # Sanitize non-finite float inputs (e.g., NaN/Inf) so JSON serialization never crashes.
        cleaned_errors = []
        for err in exc.errors():
            item = dict(err)
            val = item.get("input")
            if isinstance(val, float) and (val != val or val in (float("inf"), float("-inf"))):
                item["input"] = str(val)
            cleaned_errors.append(item)
        return JSONResponse(status_code=422, content={"detail": cleaned_errors})

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/", include_in_schema=False)
    def serve_home() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/api/geocode")
    def geocode_cities(
        q: str = Query(..., min_length=1, max_length=100),
        limit: int = Query(default=5, ge=1, le=10),
    ) -> dict[str, Any]:
        cleaned = q.strip()
        if not cleaned:
            raise HTTPException(status_code=422, detail="Search query cannot be empty.")
        try:
            return active_client.search_locations(cleaned, limit=limit)
        except UpstreamTimeoutError as err:
            raise HTTPException(status_code=504, detail=str(err)) from err
        except UpstreamRateLimitError as err:
            raise HTTPException(status_code=429, detail=str(err)) from err
        except UpstreamBadGatewayError as err:
            raise HTTPException(status_code=502, detail=str(err)) from err

    @app.get("/api/forecast")
    def get_forecast(
        lat: float = Query(..., ge=-90.0, le=90.0, allow_inf_nan=False),
        lon: float = Query(..., ge=-180.0, le=180.0, allow_inf_nan=False),
        units: Units = Query(default="celsius"),
    ) -> dict[str, Any]:
        try:
            return active_client.get_forecast(lat=lat, lon=lon, units=units)
        except UpstreamTimeoutError as err:
            raise HTTPException(status_code=504, detail=str(err)) from err
        except UpstreamRateLimitError as err:
            raise HTTPException(status_code=429, detail=str(err)) from err
        except UpstreamBadGatewayError as err:
            raise HTTPException(status_code=502, detail=str(err)) from err

    @app.get("/api/favorites")
    def list_favorites() -> dict[str, Any]:
        items = active_db.list_favorites()
        return {"favorites": items, "count": len(items)}

    @app.post("/api/favorites", status_code=status.HTTP_201_CREATED)
    def add_favorite(payload: FavoriteCreate) -> dict[str, Any]:
        try:
            return active_db.add_favorite(payload)
        except DuplicateFavoriteError as err:
            raise HTTPException(status_code=409, detail=str(err)) from err

    @app.delete("/api/favorites/{fav_id}")
    def delete_favorite(fav_id: int) -> dict[str, Any]:
        if not active_db.delete_favorite(fav_id):
            raise HTTPException(status_code=404, detail="Favorite city not found.")
        return {"deleted": True, "id": fav_id}

    return app


app = create_app()
