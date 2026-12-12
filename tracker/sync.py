"""Aggregation of hourly data into daily rows and their sync to Notion.

Used by the server (normal mode) and by the PC collector when no server is configured.
"""

from __future__ import annotations

import hashlib
import json
import logging
from bisect import bisect_right
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from . import notion as N
from .config import Config
from .daily import DaySummary, SettingEntry, day_bounds, summarize
from .db import Store

log = logging.getLogger(__name__)
SYNC_DAYS = 8  # recent local days that are always recomputed


@dataclass
class Tariff:
    since: date
    price: float  # €/kWh
    base_month: float  # €/month


class Tariffs:
    def __init__(self, items: list[Tariff], fallback: float):
        self.items = sorted(items, key=lambda t: t.since)
        self.fallback = fallback
        self._dates = [t.since for t in self.items]

    def on(self, day: date) -> Tariff:
        i = bisect_right(self._dates, day) - 1
        if i >= 0:
            return self.items[i]
        if self.items:  # before the first entry: use the first one
            return self.items[0]
        return Tariff(date.min, self.fallback, 0.0)

    def fingerprint(self) -> str:
        return json.dumps([(t.since.isoformat(), t.price, t.base_month) for t in self.items])


def load_tariffs(n: N.Notion | None, cfg: Config) -> Tariffs:
    items: list[Tariff] = []
    if n and cfg.notion_tariffs_ds:
        for page in n.query(cfg.notion_tariffs_ds):
            since = N.read_date(page, N.P_TARIFF_FROM)
            price = N.read_number(page, N.P_TARIFF_PRICE)
            if since is None or price is None:
                continue
            items.append(Tariff(since.date(), float(price), float(N.read_number(page, N.P_TARIFF_BASE) or 0)))
    return Tariffs(items, cfg.tariff_eur_per_kwh)


def load_settings_log(n: N.Notion, cfg: Config) -> list[SettingEntry]:
    entries = []
    for page in n.query(cfg.notion_settings_ds):
        heater = N.read_select(page, N.P_HEATER)
        if not heater:
            continue
        when = N.read_date(page, N.P_WHEN)
        if when is None:  # fall back to the time the row was created
            when = datetime.fromisoformat(page["created_time"].replace("Z", "+00:00"))
        if when.tzinfo is None:
            when = when.replace(tzinfo=cfg.timezone)
        entries.append(
            SettingEntry(
                heater=heater,
                when=when,
                set_c=N.read_number(page, N.P_SET_C),
                mode=N.read_select(page, N.P_MODE),
                room_c=N.read_number(page, N.P_ROOM_C),
            )
        )
    return entries


def heater_devices(cfg: Config, store: Store) -> dict[str, str]:
    """{device_id: heater name} for every plug known to the store."""
    out = {}
    for device_id, nickname, _ in store.plugs():
        h = cfg.heater_by_plug(nickname)
        if h:
            out[device_id] = h.name
    return out


def build_summaries(
    cfg: Config,
    store: Store,
    settings: list[SettingEntry],
    tariffs: Tariffs,
    first_day: date,
    last_day: date,
) -> list[DaySummary]:
    devices = heater_devices(cfg, store)
    out: list[DaySummary] = []
    day = first_day
    while day <= last_day:
        start, end = day_bounds(day, cfg.timezone)
        weather = store.weather_between(start, end)
        price = tariffs.on(day).price
        for device_id, heater in devices.items():
            energy = store.energy_between(device_id, start, end)
            daily = store.daily_wh(device_id, day.isoformat())
            if energy or daily:
                out.append(summarize(day, heater, energy, weather, settings, cfg.timezone, price,
                                     cfg.base_temperature_c, daily))
        day += timedelta(days=1)
    return out


def day_properties(s: DaySummary) -> dict:
    return {
        N.P_TITLE_DAYS: N.title(f"{s.day.strftime('%d.%m.%Y')} · {s.heater}"),
        N.P_DATE: N.date_prop(s.day.isoformat()),
        N.P_HEATER: N.select(s.heater),
        N.P_KWH: N.number(s.kwh),
        N.P_COST: N.number(s.cost_eur),
        N.P_OUT_AVG: N.number(s.out_avg),
        N.P_OUT_MIN: N.number(s.out_min),
        N.P_OUT_MAX: N.number(s.out_max),
        N.P_OUT_RANGE: N.select(s.out_range),
        N.P_HDD: N.number(s.hdd),
        N.P_KWH_PER_HDD: N.number(s.kwh_per_hdd),
        N.P_SET_C: N.number(s.set_c),
        N.P_MODE: N.select(s.mode),
        N.P_ROOM_C: N.number(s.room_c),
        N.P_HOURS: N.number(s.hours_with_data),
        N.P_KEY: N.rich_text(s.key),
    }


def sync_days(n: N.Notion, store: Store, summaries: list[DaySummary], days_ds: str) -> int:
    written = 0
    for s in summaries:
        props = day_properties(s)
        digest = hashlib.sha1(json.dumps(props, sort_keys=True, default=str).encode()).hexdigest()
        cached = store.notion_day(s.day.isoformat(), s.heater)
        if cached and cached[1] == digest:
            continue
        page_id = cached[0] if cached else None
        if page_id is None:  # local cache lost? look the row up by its key
            found = n.query(days_ds, {"property": N.P_KEY, "rich_text": {"equals": s.key}})
            page_id = found[0]["id"] if found else None
        try:
            if page_id:
                n.update_page(page_id, props)
            else:
                page_id = n.create_page(days_ds, props)["id"]
        except N.NotionError as exc:
            if page_id and "archived" in str(exc).lower():  # row was deleted in Notion
                found = n.query(days_ds, {"property": N.P_KEY, "rich_text": {"equals": s.key}})
                if found:  # another row with the same key exists: use it
                    page_id = found[0]["id"]
                    n.update_page(page_id, props)
                else:
                    page_id = n.create_page(days_ds, props)["id"]
            else:
                raise
        store.set_notion_day(s.day.isoformat(), s.heater, page_id, digest)
        store.con.commit()
        written += 1
    return written


def oldest_day(cfg: Config, store: Store) -> date | None:
    """First day with any data: hourly values or the plug's daily totals."""
    days = []
    oldest = store.oldest_energy_utc()
    if oldest:
        days.append(oldest.astimezone(cfg.timezone).date())
    daily = store.oldest_daily_day()
    if daily:
        days.append(date.fromisoformat(daily))
    return min(days) if days else None


def refresh(cfg: Config, store: Store, n: N.Notion) -> tuple[list[DaySummary], int]:
    """Recomputes recent days (all days when settings or tariffs changed) and writes them to Notion."""
    settings = load_settings_log(n, cfg)
    tariffs = load_tariffs(n, cfg)
    today = datetime.now(cfg.timezone).date()
    first_day = today - timedelta(days=SYNC_DAYS - 1)
    fingerprint = hashlib.sha1(
        json.dumps(
            [[(e.heater, e.when.isoformat(), e.set_c, e.mode, e.room_c) for e in settings], tariffs.fingerprint()],
            sort_keys=True,
        ).encode()
    ).hexdigest()
    if fingerprint != store.get("inputs_hash"):
        first_day = min(first_day, oldest_day(cfg, store) or first_day)
        log.info("settings/tariffs changed, recomputing from %s", first_day)
    summaries = build_summaries(cfg, store, settings, tariffs, first_day, today)
    written = sync_days(n, store, summaries, cfg.notion_days_ds)
    store.set("inputs_hash", fingerprint)
    store.con.commit()
    return summaries, written
