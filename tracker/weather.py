"""Hourly outdoor temperature from Open-Meteo (free, no API key)."""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
from datetime import datetime, timezone

API = "https://api.open-meteo.com/v1/forecast"


def fetch_hourly(latitude: float, longitude: float, past_days: int = 10) -> list[tuple[datetime, float]]:
    """Returns (hour start in UTC, temperature °C) for the last `past_days` days up to now."""
    query = urllib.parse.urlencode(
        {
            "latitude": latitude,
            "longitude": longitude,
            "hourly": "temperature_2m",
            "past_days": past_days,
            "forecast_days": 1,
            "timezone": "UTC",
        }
    )
    req = urllib.request.Request(f"{API}?{query}", headers={"User-Agent": "tapo-heating-tracker"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.load(resp)

    now = datetime.now(timezone.utc)
    rows: list[tuple[datetime, float]] = []
    for t, temp in zip(data["hourly"]["time"], data["hourly"]["temperature_2m"]):
        if temp is None:
            continue
        ts = datetime.fromisoformat(t).replace(tzinfo=timezone.utc)
        if ts <= now:  # keep observed hours only, no forecast
            rows.append((ts, float(temp)))
    return rows
