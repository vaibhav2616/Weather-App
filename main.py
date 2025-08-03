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


