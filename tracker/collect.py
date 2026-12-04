"""Collector: plugs + weather -> SQLite -> Notion daily rows.

Run hourly by Windows Task Scheduler (see windows/install_task.ps1):
    python -m tracker.collect            # respects the on/off switch in Notion
    python -m tracker.collect --force    # runs even when auto-collect is switched off
"""

from __future__ import annotations

import argparse
import asyncio
import faulthandler
import hashlib
import json
import logging
import sys
from datetime import datetime, timedelta, timezone
from logging.handlers import RotatingFileHandler

from . import notion as N
from .config import DATA_DIR, Config, load_config
from .daily import DaySummary, SettingEntry, day_bounds, summarize
from .db import Store
from .net import prefer_ipv4
from .tapo_source import read_all
from .weather import fetch_hourly

log = logging.getLogger("tracker")
SYNC_DAYS = 8  # how many recent local days are (re)written to Notion on each run


def setup_logging(verbose: bool) -> None:
    DATA_DIR.mkdir(exist_ok=True)
    handlers: list[logging.Handler] = [
        RotatingFileHandler(DATA_DIR / "collect.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    ]
    if verbose and sys.stdout:
        handlers.append(logging.StreamHandler(sys.stdout))
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s", handlers=handlers
    )


def load_settings_log(n: N.Notion, cfg: Config) -> list[SettingEntry]:
    entries = []
    for page in n.query(cfg.notion_settings_ds):
        heater = N.read_select(page, N.P_HEATER)
        when = N.read_date(page, N.P_WHEN)
        if not heater:
            continue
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
            if page_id and "archived" in str(exc).lower():  # row was deleted in Notion: recreate
                page_id = n.create_page(days_ds, props)["id"]
            else:
                raise
        store.set_notion_day(s.day.isoformat(), s.heater, page_id, digest)
        written += 1
    return written


LOCK_FILE = DATA_DIR / "collect.lock"


def acquire_lock() -> bool:
    """Prevents two collectors (scheduled + manual) from running at once."""
    import os
    import time

    if LOCK_FILE.exists() and time.time() - LOCK_FILE.stat().st_mtime < 15 * 60:
        return False
    LOCK_FILE.write_text(str(os.getpid()))
    return True


def run(cfg: Config, force: bool) -> str:
    n = N.Notion(cfg.notion_token) if cfg.notion_token else None
    if n and not force and not N.is_enabled(n, cfg.notion_control_page):
        log.info("auto-collect is switched off in Notion, nothing to do")
        return "skipped"

    store = Store(DATA_DIR / "tracker.db")
    problems: list[str] = []
    try:
        # 1. plugs
        known_ips = cfg.tapo_plug_ips + [ip for _, _, ip in store.plugs() if ip]
        readings = asyncio.run(
            read_all(cfg.tapo_username, cfg.tapo_password, known_ips, len(cfg.heaters), cfg.tapo_discovery_target)
        )
        heater_of_device: dict[str, str] = {}
        for r in readings:
            store.upsert_plug(r.device_id, r.nickname, r.model, r.ip)
            store.upsert_energy(r.device_id, r.hourly)
            heater = cfg.heater_by_plug(r.nickname)
            if heater:
                heater_of_device[r.device_id] = heater.name
            else:
                problems.append(f"розетка «{r.nickname}» не описана в config.json")
        # devices seen earlier but not reachable now still have stored data
        for device_id, nickname, _ in store.plugs():
            h = cfg.heater_by_plug(nickname)
            if h and device_id not in heater_of_device:
                heater_of_device[device_id] = h.name
                problems.append(f"{h.name}: розетка не ответила")
        log.info("plugs read: %d of %d", len(readings), len(cfg.heaters))

        # 2. weather
        try:
            store.upsert_weather(fetch_hourly(cfg.latitude, cfg.longitude))
        except Exception as exc:
            log.warning("weather failed: %s", exc)
            problems.append("погода недоступна")
        store.con.commit()

        # 3. Notion
        if n is None:
            log.info("NOTION_TOKEN not set, skipping Notion sync")
            return "ok (без Notion)"
        settings = load_settings_log(n, cfg)
        today = datetime.now(cfg.timezone).date()
        first_day = today - timedelta(days=SYNC_DAYS - 1)
        # When the settings log changed (new, edited or deleted rows), recompute every day
        # we have data for, so a correction of an old entry reaches all affected days.
        settings_hash = hashlib.sha1(
            json.dumps([(e.heater, e.when.isoformat(), e.set_c, e.mode, e.room_c) for e in settings],
                       sort_keys=True).encode()
        ).hexdigest()
        if settings_hash != store.get("settings_hash"):
            oldest = store.oldest_energy_utc()
            if oldest:
                first_day = min(first_day, oldest.astimezone(cfg.timezone).date())
            log.info("settings log changed, recomputing from %s", first_day)
        summaries: list[DaySummary] = []
        for offset in range((today - first_day).days, -1, -1):
            day = today - timedelta(days=offset)
            start, end = day_bounds(day, cfg.timezone)
            weather = store.weather_between(start, end)
            for device_id, heater in heater_of_device.items():
                energy = store.energy_between(device_id, start, end)
                if not energy:
                    continue
                summaries.append(
                    summarize(day, heater, energy, weather, settings, cfg.timezone,
                              cfg.tariff_eur_per_kwh, cfg.base_temperature_c)
                )
        written = sync_days(n, store, summaries, cfg.notion_days_ds)
        store.set("settings_hash", settings_hash)
        store.con.commit()
        log.info("notion: %d day row(s) written", written)

        today_kwh = sum(s.kwh for s in summaries if s.day == today)
        status = f"OK: {len(readings)}/{len(cfg.heaters)} розеток, сегодня {today_kwh:.1f} кВт·ч"
        if problems:
            status += " | " + "; ".join(problems)
        N.report_run(n, cfg.notion_control_page, datetime.now(cfg.timezone), status)
        return status
    finally:
        store.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--force", action="store_true", help="run even if auto-collect is switched off")
    parser.add_argument("-v", "--verbose", action="store_true", help="also print the log to the console")
    args = parser.parse_args()
    if sys.platform == "win32" and sys.stdout:
        sys.stdout.reconfigure(encoding="utf-8")
    setup_logging(args.verbose)
    prefer_ipv4()
    # watchdog: if anything hangs, write the stack to the log and exit instead of blocking the next runs
    watchdog_log = open(DATA_DIR / "watchdog.log", "a", encoding="utf-8")
    faulthandler.dump_traceback_later(600, exit=True, file=watchdog_log)
    cfg = load_config()
    if not acquire_lock():
        log.info("another collector is running, exiting")
        return
    try:
        result = run(cfg, args.force)
        log.info("done: %s", result)
    except Exception as exc:
        log.exception("collector failed")
        if cfg.notion_token:
            try:
                N.report_run(N.Notion(cfg.notion_token), cfg.notion_control_page,
                             datetime.now(timezone.utc).astimezone(cfg.timezone), f"Ошибка: {exc}")
            except Exception:
                pass
        sys.exit(1)
    finally:
        LOCK_FILE.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
