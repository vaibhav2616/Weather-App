# SkyCast Weather API

**Level 6 — Beginner Foundation**

A modern weather forecast web app built with **FastAPI**, **Open-Meteo** (zero API key required), **SQLite**, and accessible **Modern Web Guidance** UI patterns.

![SkyCast Weather Preview](preview.png)

## What You Will Learn

- Proxying an external REST API safely with `httpx.Client` (`follow_redirects=False` and explicit timeouts)
- Mapping upstream errors deterministically (`429` rate limit, `502` bad gateway, `504` gateway timeout)
- Implementing a bounded in-memory `TTLCache` storing canonical Celsius and converting `°C ↔ °F` in pure Python
- Enforcing strict finite coordinate bounds (`allow_inf_nan=False`) on both query parameters and Pydantic bodies
- Building accessible `<search>` forms with `:user-invalid` + `aria-invalid`, light/dark `color-scheme`, and dynamic SVG sparklines

## How to Run

```bash
pip install -r requirements.txt
python app.py
```

- Web UI: **http://127.0.0.1:8000**
- Interactive Swagger Docs: **http://127.0.0.1:8000/docs**

## API Endpoints

| Method | Path | Description |
|---|---|---|
| `GET` | `/api/geocode` | Search cities via Open-Meteo geocoding (`?q=`, `?limit=`) |
| `GET` | `/api/forecast` | Current weather, 24h hourly, and 7-day forecast (`?lat=`, `?lon=`, `?units=`) |
| `GET` | `/api/favorites` | List pinned cities from SQLite |
| `POST` | `/api/favorites` | Pin a favorite city (`409` on duplicate coordinates) |
| `DELETE` | `/api/favorites/{id}` | Unpin a saved city |

## Running Tests (100% Offline)

```bash
python -m pytest -v
```
