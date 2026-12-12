"""Builds per-heater daily summaries from hourly data and the manual settings log."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo


@dataclass
class SettingEntry:
    heater: str
    when: datetime  # aware
    set_c: float | None
    mode: str | None
    room_c: float | None


@dataclass
class DaySummary:
    day: date
    heater: str
    kwh: float
    hours_with_data: int
    cost_eur: float
    out_avg: float | None
    out_min: float | None
    out_max: float | None
    hdd: float | None  # heating degree day
    kwh_per_hdd: float | None
    set_c: float | None
    mode: str | None
    room_c: float | None

    @property
    def key(self) -> str:
        return f"{self.day.isoformat()}|{self.heater}"

    @property
    def out_range(self) -> str | None:
        t = self.out_avg
        if t is None:
            return None
        if t < -5:
            return "ниже -5"
        if t < 0:
            return "-5…0"
        if t < 5:
            return "0…5"
        if t < 10:
            return "5…10"
        return "10+"


def day_bounds(day: date, tz: ZoneInfo) -> tuple[datetime, datetime]:
    start = datetime.combine(day, time.min, tzinfo=tz)
    end = datetime.combine(day + timedelta(days=1), time.min, tzinfo=tz)
    return start.astimezone(timezone.utc), end.astimezone(timezone.utc)


def latest_setting(entries: list[SettingEntry], heater: str, until: datetime) -> tuple[float | None, str | None]:
    """Set temperature and mode in force at `until` (last entry before it that has them)."""
    set_c = mode = None
    for e in sorted((e for e in entries if e.heater == heater and e.when < until), key=lambda e: e.when):
        if e.set_c is not None:
            set_c = e.set_c
        if e.mode:
            mode = e.mode
    return set_c, mode


def room_average(entries: list[SettingEntry], heater: str, start: datetime, end: datetime) -> float | None:
    values = [e.room_c for e in entries if e.heater == heater and start <= e.when < end and e.room_c is not None]
    return round(sum(values) / len(values), 1) if values else None


def summarize(
    day: date,
    heater: str,
    energy: list[tuple[datetime, int]],
    weather: list[tuple[datetime, float]],
    settings: list[SettingEntry],
    tz: ZoneInfo,
    tariff: float,
    base_c: float,
    daily_wh: int | None = None,
) -> DaySummary:
    start, end = day_bounds(day, tz)
    # the plug's daily total is authoritative when hourly values are incomplete
    wh = max(sum(v for _, v in energy), daily_wh or 0)
    kwh = round(wh / 1000, 3)
    temps = [c for _, c in weather]
    out_avg = round(sum(temps) / len(temps), 1) if temps else None
    hdd = round(max(0.0, base_c - out_avg), 1) if out_avg is not None else None
    set_c, mode = latest_setting(settings, heater, end)
    return DaySummary(
        day=day,
        heater=heater,
        kwh=kwh,
        hours_with_data=len(energy),
        cost_eur=round(kwh * tariff, 2),
        out_avg=out_avg,
        out_min=round(min(temps), 1) if temps else None,
        out_max=round(max(temps), 1) if temps else None,
        hdd=hdd,
        kwh_per_hdd=round(kwh / hdd, 2) if hdd and hdd >= 1 else None,
        set_c=set_c,
        mode=mode,
        room_c=room_average(settings, heater, start, end),
    )
