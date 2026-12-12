"""Local SQLite storage for hourly energy and weather data."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS plugs (
    device_id  TEXT PRIMARY KEY,
    nickname   TEXT NOT NULL,
    model      TEXT,
    ip         TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS energy_hourly (
    device_id  TEXT NOT NULL,
    start_utc  TEXT NOT NULL,   -- ISO 8601, UTC, start of the hour
    wh         INTEGER NOT NULL,
    PRIMARY KEY (device_id, start_utc)
);
CREATE TABLE IF NOT EXISTS energy_daily (
    device_id  TEXT NOT NULL,
    day        TEXT NOT NULL,   -- local date YYYY-MM-DD (as the plug counts it)
    wh         INTEGER NOT NULL,
    PRIMARY KEY (device_id, day)
);
CREATE TABLE IF NOT EXISTS weather_hourly (
    time_utc   TEXT PRIMARY KEY, -- ISO 8601, UTC, start of the hour
    temp_c     REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS notion_days (
    day        TEXT NOT NULL,
    heater     TEXT NOT NULL,
    page_id    TEXT NOT NULL,
    hash       TEXT,
    PRIMARY KEY (day, heater)
);
CREATE TABLE IF NOT EXISTS current_power (
    device_id  TEXT PRIMARY KEY,
    watts      INTEGER,
    at_utc     TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS kv (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""


def utc_iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_utc(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.con = sqlite3.connect(path, timeout=30)
        self.con.executescript(SCHEMA)

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def close(self) -> None:
        self.con.commit()
        self.con.close()

    # plugs
    def upsert_plug(self, device_id: str, nickname: str, model: str, ip: str) -> None:
        self.con.execute(
            "INSERT INTO plugs VALUES (?,?,?,?,?) ON CONFLICT(device_id) DO UPDATE SET "
            "nickname=excluded.nickname, model=excluded.model, ip=excluded.ip, updated_at=excluded.updated_at",
            (device_id, nickname, model, ip, utc_iso(datetime.now(timezone.utc))),
        )

    def plugs(self) -> list[tuple[str, str, str]]:
        """(device_id, nickname, ip)"""
        return list(self.con.execute("SELECT device_id, nickname, ip FROM plugs"))

    # energy
    def upsert_energy(self, device_id: str, rows: list[tuple[datetime, int]]) -> int:
        self.con.executemany(
            # MAX: a finished hour only grows to its final value. Hours that have dropped out of
            # the plug's ~7-day memory come back as 0 and must not overwrite the stored value.
            "INSERT INTO energy_hourly VALUES (?,?,?) ON CONFLICT(device_id, start_utc) "
            "DO UPDATE SET wh=MAX(wh, excluded.wh)",
            [(device_id, utc_iso(t), wh) for t, wh in rows],
        )
        return len(rows)

    def upsert_daily(self, device_id: str, rows: list[tuple[str, int]]) -> None:
        self.con.executemany(
            "INSERT INTO energy_daily VALUES (?,?,?) ON CONFLICT(device_id, day) DO UPDATE SET wh=MAX(wh, excluded.wh)",
            [(device_id, d, wh) for d, wh in rows],
        )

    def daily_wh(self, device_id: str, day: str) -> int | None:
        row = self.con.execute("SELECT wh FROM energy_daily WHERE device_id=? AND day=?", (device_id, day)).fetchone()
        return row[0] if row else None

    def daily_all(self, device_id: str) -> list[tuple[str, int]]:
        return list(self.con.execute("SELECT day, wh FROM energy_daily WHERE device_id=? ORDER BY day", (device_id,)))

    def energy_between(self, device_id: str, start: datetime, end: datetime) -> list[tuple[datetime, int]]:
        cur = self.con.execute(
            "SELECT start_utc, wh FROM energy_hourly WHERE device_id=? AND start_utc>=? AND start_utc<? "
            "ORDER BY start_utc",
            (device_id, utc_iso(start), utc_iso(end)),
        )
        return [(parse_utc(t), wh) for t, wh in cur]

    def oldest_daily_day(self) -> str | None:
        row = self.con.execute("SELECT MIN(day) FROM energy_daily").fetchone()
        return row[0] if row and row[0] else None

    def oldest_energy_utc(self) -> datetime | None:
        row = self.con.execute("SELECT MIN(start_utc) FROM energy_hourly").fetchone()
        return parse_utc(row[0]) if row and row[0] else None

    def last_energy_utc(self, device_id: str) -> datetime | None:
        row = self.con.execute(
            "SELECT MAX(start_utc) FROM energy_hourly WHERE device_id=?", (device_id,)
        ).fetchone()
        return parse_utc(row[0]) if row and row[0] else None

    def max_hourly_wh(self, device_id: str) -> int:
        row = self.con.execute("SELECT MAX(wh) FROM energy_hourly WHERE device_id=?", (device_id,)).fetchone()
        return int(row[0] or 0)

    # current power (latest reading per plug)
    def set_power(self, device_id: str, watts: int | None, at: datetime) -> None:
        self.con.execute(
            "INSERT INTO current_power VALUES (?,?,?) ON CONFLICT(device_id) DO UPDATE SET "
            "watts=excluded.watts, at_utc=excluded.at_utc",
            (device_id, watts, utc_iso(at)),
        )

    def powers(self) -> list[tuple[str, int | None, datetime]]:
        return [(d, w, parse_utc(t)) for d, w, t in self.con.execute("SELECT device_id, watts, at_utc FROM current_power")]

    # weather
    def upsert_weather(self, rows: list[tuple[datetime, float]]) -> int:
        self.con.executemany(
            "INSERT INTO weather_hourly VALUES (?,?) ON CONFLICT(time_utc) DO UPDATE SET temp_c=excluded.temp_c",
            [(utc_iso(t), c) for t, c in rows],
        )
        return len(rows)

    def weather_between(self, start: datetime, end: datetime) -> list[tuple[datetime, float]]:
        cur = self.con.execute(
            "SELECT time_utc, temp_c FROM weather_hourly WHERE time_utc>=? AND time_utc<? ORDER BY time_utc",
            (utc_iso(start), utc_iso(end)),
        )
        return [(parse_utc(t), c) for t, c in cur]

    # notion sync cache
    def notion_day(self, day: str, heater: str) -> tuple[str, str] | None:
        row = self.con.execute(
            "SELECT page_id, hash FROM notion_days WHERE day=? AND heater=?", (day, heater)
        ).fetchone()
        return (row[0], row[1]) if row else None

    def set_notion_day(self, day: str, heater: str, page_id: str, hash_: str) -> None:
        self.con.execute(
            "INSERT INTO notion_days VALUES (?,?,?,?) ON CONFLICT(day, heater) "
            "DO UPDATE SET page_id=excluded.page_id, hash=excluded.hash",
            (day, heater, page_id, hash_),
        )

    # key/value
    def get(self, key: str) -> str | None:
        row = self.con.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        return row[0] if row else None

    def set(self, key: str, value: str) -> None:
        self.con.execute(
            "INSERT INTO kv VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value)
        )
