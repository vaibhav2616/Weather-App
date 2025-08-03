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


