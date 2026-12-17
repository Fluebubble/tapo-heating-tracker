"""Server-side state and calculations shared by the web app, the bot and the cron tasks."""

from __future__ import annotations

import logging
import statistics
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from tracker import notion as N
from tracker.config import DATA_DIR, Config, load_config
from tracker.daily import DaySummary, SettingEntry
from tracker.db import Store, parse_utc, utc_iso
from tracker.sync import Tariffs, build_summaries, heater_devices, load_settings_log, load_tariffs
from tracker.weather import fetch_daily_forecast, fetch_hourly

log = logging.getLogger("server")


def cfg() -> Config:
    return load_config()


def store() -> Store:
    return Store(DATA_DIR / "tracker.db")


def notion(c: Config) -> N.Notion:
    return N.Notion(c.notion_token)


# --- small TTL cache for Notion reads (the web app process lives between requests) ---
_cache: dict[str, tuple[float, object]] = {}


def cached(key: str, ttl: float, fn):
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    value = fn()
    _cache[key] = (time.time(), value)
    return value


def invalidate(*keys: str) -> None:
    for k in keys:
        _cache.pop(k, None)


def settings_log(c: Config) -> list[SettingEntry]:
    return cached("settings", 120, lambda: load_settings_log(notion(c), c))


def tariffs(c: Config) -> Tariffs:
    return cached("tariffs", 300, lambda: load_tariffs(notion(c), c))


def autocollect_enabled(c: Config) -> bool:
    return cached("enabled", 60, lambda: N.is_enabled(notion(c), c.notion_control_page))


# --- ingest from the PC collector ---
def ingest(c: Config, payload: dict) -> dict:
    now = datetime.now(timezone.utc)
    with store() as s:
        for p in payload.get("plugs", []):
            s.upsert_plug(p["device_id"], p["nickname"], p.get("model", ""), p.get("ip", ""))
            rows = [(parse_utc(t), int(wh)) for t, wh in p.get("hourly", [])]
            s.upsert_energy(p["device_id"], rows)
            s.upsert_daily(p["device_id"], [(d, int(wh)) for d, wh in p.get("daily", [])])
            s.set_power(p["device_id"], p.get("current_power_w"), now)
        s.set("last_ingest", utc_iso(now))
        s.set("last_ingest_plugs", str(len(payload.get("plugs", []))))
        s.con.commit()
    return {"status": "ok", "plugs": len(payload.get("plugs", []))}


def update_weather(c: Config, s: Store, force: bool = False) -> None:
    last = s.get("weather_at")
    if not force and last and datetime.now(timezone.utc) - parse_utc(last) < timedelta(minutes=50):
        return
    s.upsert_weather(fetch_hourly(c.latitude, c.longitude, past_days=14))
    s.set("weather_at", utc_iso(datetime.now(timezone.utc)))
    s.con.commit()


def forecast(c: Config) -> list[dict]:
    return cached("forecast", 3 * 3600, lambda: fetch_daily_forecast(c.latitude, c.longitude, str(c.timezone)))


# --- summaries straight from the local store (no Notion writes) ---
def today(c: Config) -> date:
    return datetime.now(c.timezone).date()


def summaries(c: Config, s: Store, first: date, last: date | None = None) -> list[DaySummary]:
    return build_summaries(c, s, settings_log(c), tariffs(c), first, last or today(c))


def by_day(items: list[DaySummary]) -> dict[date, list[DaySummary]]:
    out: dict[date, list[DaySummary]] = {}
    for x in items:
        out.setdefault(x.day, []).append(x)
    return dict(sorted(out.items()))


def current_settings(c: Config) -> dict[str, tuple[float | None, str | None, datetime | None]]:
    """{heater: (set °C, mode, since)} — the latest values in force now."""
    out: dict[str, tuple[float | None, str | None, datetime | None]] = {}
    for e in sorted(settings_log(c), key=lambda e: e.when):
        set_c, mode, since = out.get(e.heater, (None, None, None))
        if e.set_c is not None:
            set_c, since = e.set_c, e.when
        if e.mode:
            mode, since = e.mode, e.when
        out[e.heater] = (set_c, mode, since)
    return out


def setting_label(set_c: float | None, mode: str | None) -> str:
    parts = []
    if set_c is not None:
        parts.append(f"{set_c:g}°")
    if mode:
        parts.append(mode)
    return " ".join(parts) or "не задано"


# --- forecast for the month ---
@dataclass
class MonthForecast:
    month_kwh: float
    month_eur: float
    forecast_kwh: float
    forecast_eur: float
    base_eur: float
    days_left: int


def month_forecast(c: Config, s: Store) -> MonthForecast:
    t = today(c)
    first = t.replace(day=1)
    next_month = (first + timedelta(days=32)).replace(day=1)
    items = summaries(c, s, first, t)
    month_kwh = sum(x.kwh for x in items)
    month_eur = sum(x.cost_eur for x in items)
    # model: daily kWh ≈ k · HDD per heater, fitted on the last 21 days
    hist = summaries(c, s, t - timedelta(days=21), t - timedelta(days=1))
    total_kwh = sum(x.kwh for x in hist)
    hdd_by_day = {x.day: x.hdd for x in hist if x.hdd is not None}
    total_hdd = sum(hdd_by_day.values())
    k = total_kwh / total_hdd if total_hdd > 0 else 0.0
    avg_daily = total_kwh / max(1, len({x.day for x in hist}))
    fc = {d["date"]: d for d in forecast(c)}
    recent_hdd = list(hdd_by_day.values())[-7:]
    fallback_hdd = sum(recent_hdd) / len(recent_hdd) if recent_hdd else None
    rest_kwh = 0.0
    day = t
    # today: what is still to come is roughly the share of the day that has not passed yet
    hours_left_today = 24 - datetime.now(c.timezone).hour
    while day < next_month:
        f = fc.get(day.isoformat())
        hdd = max(0.0, c.base_temperature_c - f["mean"]) if f and f["mean"] is not None else fallback_hdd
        est = k * hdd if (k and hdd is not None) else avg_daily
        rest_kwh += est * (hours_left_today / 24 if day == t else 1)
        day += timedelta(days=1)
    price = tariffs(c).on(t).price
    base = tariffs(c).on(t).base_month
    return MonthForecast(
        month_kwh=month_kwh,
        month_eur=month_eur,
        forecast_kwh=month_kwh + rest_kwh,
        forecast_eur=month_eur + rest_kwh * price,
        base_eur=base,
        days_left=(next_month - t).days,
    )


# --- anomaly detection on daily data ---
def anomalies(c: Config, s: Store, day: date) -> list[str]:
    out = []
    hist = summaries(c, s, day - timedelta(days=14), day)
    for heater in {x.heater for x in hist}:
        series = [x for x in hist if x.heater == heater]
        target = next((x for x in series if x.day == day), None)
        past = [x.kwh_per_hdd for x in series if x.day < day and x.kwh_per_hdd]
        if not target or not target.kwh_per_hdd or len(past) < 5 or target.kwh < 2:
            continue
        median = statistics.median(past)
        if median and target.kwh_per_hdd > c.alerts.anomaly_factor * median:
            out.append(
                f"{heater}: {target.kwh:.1f} кВт·ч — с поправкой на погоду в "
                f"{target.kwh_per_hdd / median:.1f} раза больше обычного"
            )
    return out


def heater_power(c: Config, s: Store, device_id: str, heater: str) -> int:
    h = c.heater(heater)
    if h and h.power_w:
        return h.power_w
    return s.max_hourly_wh(device_id)


def full_power_streaks(c: Config, s: Store) -> list[tuple[str, int, datetime]]:
    """(heater, hours, streak start) for heaters running near full power for N+ hours until now."""
    out = []
    now = datetime.now(timezone.utc)
    for device_id, heater in heater_devices(c, s).items():
        power = heater_power(c, s, device_id, heater)
        if power < 300:
            continue
        rows = s.energy_between(device_id, now - timedelta(hours=24), now + timedelta(hours=1))
        # the current hour is incomplete, judge on finished hours only
        rows = [(t, wh) for t, wh in rows if t + timedelta(hours=1) <= now]
        if not rows or now - (rows[-1][0] + timedelta(hours=1)) > timedelta(hours=2):
            continue
        hours = 0
        start = None
        for t, wh in reversed(rows):
            if wh >= 0.9 * power:
                hours += 1
                start = t
            else:
                break
        if hours >= c.alerts.full_power_hours:
            out.append((heater, hours, start))
    return out


def store_oldest_day(c: Config, s: Store) -> date:
    from tracker.sync import oldest_day

    return oldest_day(c, s) or today(c)


def report_data(c: Config) -> dict:
    """Everything the Google Sheets report needs, as plain JSON."""
    from tracker import notion as N  # local import keeps module import light

    with store() as s:
        first = store_oldest_day(c, s)
        items = summaries(c, s, first, today(c))
        f = month_forecast(c, s)
    meter = []
    if c.notion_meter_ds:
        for r in notion(c).query(c.notion_meter_ds, sorts=[{"property": N.P_METER_DATE, "direction": "ascending"}]):
            d, v = N.read_date(r, N.P_METER_DATE), N.read_number(r, N.P_METER_VALUE)
            if d and v is not None:
                meter.append({"date": d.date().isoformat(), "kwh": v})
    t = tariffs(c)
    return {
        "generated_at": datetime.now(c.timezone).isoformat(timespec="seconds"),
        "heaters": [{"name": h.name, "power_w": h.power_w, "shared_with": h.shared_with} for h in c.heaters],
        "days": [
            {
                "date": x.day.isoformat(), "heater": x.heater, "kwh": x.kwh, "cost": x.cost_eur,
                "price": t.on(x.day).price, "out_avg": x.out_avg, "out_min": x.out_min, "out_max": x.out_max,
                "hdd": x.hdd, "kwh_per_hdd": x.kwh_per_hdd, "set_c": x.set_c, "mode": x.mode,
                "room_c": x.room_c, "hours": x.hours_with_data,
            }
            for x in items
        ],
        "tariffs": [{"since": x.since.isoformat(), "price": x.price, "base_month": x.base_month} for x in t.items],
        "meter": meter,
        "forecast": {"month_kwh": f.month_kwh, "month_eur": f.month_eur, "forecast_kwh": f.forecast_kwh,
                     "forecast_eur": f.forecast_eur, "base_eur": f.base_eur, "days_left": f.days_left},
    }


def widget_data(c: Config) -> dict:
    """Compact, aggregate-only data for the iPhone widget (no tokens, no settings log)."""
    from tracker.daily import day_bounds
    from tracker.sync import heater_devices

    with store() as s:
        t = today(c)
        week = summaries(c, s, t - timedelta(days=6), t)
        f = month_forecast(c, s)
        devices = heater_devices(c, s)
        powers = {d: w for d, w, _ in s.powers()}
        start, end = day_bounds(t, c.timezone)
        hourly = [0.0] * 24
        for device_id in devices:
            for ts, wh in s.energy_between(device_id, start, end):
                h = ts.astimezone(c.timezone).hour
                hourly[h] += wh / 1000
        last = s.get("last_ingest")
    days = [{"date": d.isoformat(), "kwh": round(sum(x.kwh for x in xs), 2),
             "eur": round(sum(x.cost_eur for x in xs), 2)} for d, xs in by_day(week).items()]
    today_items = [x for x in week if x.day == t]
    heaters = []
    for device_id, name in sorted(devices.items(), key=lambda kv: kv[1]):
        x = next((i for i in today_items if i.heater == name), None)
        heaters.append({"name": name, "watts": powers.get(device_id), "kwh": round(x.kwh, 2) if x else 0.0})
    return {
        "updated": last,
        "today": {"kwh": round(sum(x.kwh for x in today_items), 2),
                  "eur": round(sum(x.cost_eur for x in today_items), 2),
                  "out_avg": today_items[0].out_avg if today_items else None},
        "hourly": [round(v, 2) for v in hourly],
        "days": days,
        "month": {"kwh": round(f.month_kwh, 1), "eur": round(f.month_eur, 2),
                  "forecast_eur": round(f.forecast_eur + f.base_eur, 0), "days_left": f.days_left},
        "heaters": heaters,
        "price": tariffs(c).on(t).price,
    }
