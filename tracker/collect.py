"""Collector (runs on the home PC): reads the plugs and hands the data on.

Server mode (SERVER_URL + INGEST_TOKEN set): the hourly history and current power of
every plug are posted to the server, which does all aggregation, Notion sync, bot and
alerts. Local mode (no server): aggregates and writes to Notion itself.

    python -m tracker.collect            # respects the on/off switch
    python -m tracker.collect --force    # runs even when auto-collect is switched off
"""

from __future__ import annotations

import argparse
import asyncio
import faulthandler
import json
import logging
import os
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from logging.handlers import RotatingFileHandler

from . import notion as N
from .config import DATA_DIR, Config, load_config
from .db import Store, utc_iso
from .net import prefer_ipv4
from .sync import refresh
from .tapo_source import PlugReading, read_all
from .weather import fetch_hourly

log = logging.getLogger("tracker")
LOCK_FILE = DATA_DIR / "collect.lock"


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


def acquire_lock() -> bool:
    """Prevents two collectors (scheduled + manual) from running at once."""
    if LOCK_FILE.exists() and time.time() - LOCK_FILE.stat().st_mtime < 15 * 60:
        return False
    LOCK_FILE.write_text(str(os.getpid()))
    return True


def self_update() -> None:
    """Keeps the PC copy in sync with GitHub (at most every 3 hours); new code runs next time."""
    import subprocess

    from .config import ROOT

    marker = DATA_DIR / "last_update"
    if marker.exists() and time.time() - marker.stat().st_mtime < 3 * 3600:
        return
    marker.touch()
    try:
        def git(*args):
            return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, timeout=120)

        before = git("rev-parse", "HEAD").stdout.strip()
        if git("fetch", "-q", "origin").returncode != 0:
            return
        after = git("rev-parse", "origin/main").stdout.strip()
        if after and after != before:
            changed = git("diff", "--name-only", before, after).stdout
            git("reset", "-q", "--hard", "origin/main")
            if "requirements.txt" in changed:
                subprocess.run([sys.executable.replace("pythonw", "python"), "-m", "pip", "install", "-q", "-r",
                                str(ROOT / "requirements.txt")], timeout=600)
            log.info("self-update: %s -> %s", before[:7], after[:7])
    except Exception as exc:
        log.warning("self-update failed: %s", exc)


def server_call(cfg: Config, method: str, path: str, body: dict | None = None) -> dict:
    req = urllib.request.Request(
        f"{cfg.server_url}{path}",
        data=json.dumps(body).encode() if body is not None else None,
        method=method,
        headers={"Authorization": f"Bearer {cfg.ingest_token}", "Content-Type": "application/json",
                 "User-Agent": "tapo-heating-tracker-collector"},
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.load(resp)


def read_plugs(cfg: Config, store: Store) -> list[PlugReading]:
    known_ips = cfg.tapo_plug_ips + [ip for _, _, ip in store.plugs() if ip]
    readings = asyncio.run(
        read_all(cfg.tapo_username, cfg.tapo_password, known_ips, len(cfg.heaters), cfg.tapo_discovery_target)
    )
    now = datetime.now(timezone.utc)
    for r in readings:
        store.upsert_plug(r.device_id, r.nickname, r.model, r.ip)
        store.upsert_energy(r.device_id, r.hourly)
        store.upsert_daily(r.device_id, r.daily)
        store.set_power(r.device_id, r.current_power_w, now)
    store.con.commit()
    log.info("plugs read: %d of %d", len(readings), len(cfg.heaters))
    return readings


def run_server_mode(cfg: Config, force: bool) -> str:
    if not force:
        try:
            if not server_call(cfg, "GET", "/api/config").get("enabled", True):
                log.info("auto-collect is switched off, nothing to do")
                return "skipped"
        except Exception as exc:  # server down: collect anyway, the plugs keep only 7 days
            log.warning("server config not available: %s", exc)
    with Store(DATA_DIR / "tracker.db") as store:
        readings = read_plugs(cfg, store)
        # first run against the server: send the whole local history once (it may reach further back
        # than the 7 days the plugs keep)
        backfill = store.get("server_backfilled") != cfg.server_url
        plugs = []
        for r in readings:
            hourly = r.hourly
            if backfill:
                oldest = store.oldest_energy_utc() or datetime.now(timezone.utc)
                hourly = store.energy_between(r.device_id, oldest, datetime.now(timezone.utc) + timedelta(hours=1))
            plugs.append({
                "device_id": r.device_id,
                "nickname": r.nickname,
                "model": r.model,
                "ip": r.ip,
                "current_power_w": r.current_power_w,
                "hourly": [[utc_iso(t), wh] for t, wh in hourly],
                "daily": [[d, wh] for d, wh in r.daily],
            })
        payload = {"sent_at": utc_iso(datetime.now(timezone.utc)), "expected": len(cfg.heaters), "plugs": plugs}
        res = server_call(cfg, "POST", "/api/ingest", payload)
        if backfill and res.get("status") == "ok":
            store.set("server_backfilled", cfg.server_url)
            store.con.commit()
    return f"sent {len(readings)} plug(s) to server{' (full history)' if backfill else ''}: {res.get('status')}"


def run_local_mode(cfg: Config, force: bool) -> str:
    n = N.Notion(cfg.notion_token) if cfg.notion_token else None
    if n and not force and not N.is_enabled(n, cfg.notion_control_page):
        log.info("auto-collect is switched off in Notion, nothing to do")
        return "skipped"
    with Store(DATA_DIR / "tracker.db") as store:
        readings = read_plugs(cfg, store)
        try:
            store.upsert_weather(fetch_hourly(cfg.latitude, cfg.longitude))
            store.con.commit()
        except Exception as exc:
            log.warning("weather failed: %s", exc)
        if n is None:
            return "ok (без Notion)"
        summaries, written = refresh(cfg, store, n)
    today = datetime.now(cfg.timezone).date()
    today_kwh = sum(s.kwh for s in summaries if s.day == today)
    status = f"OK: {len(readings)}/{len(cfg.heaters)} розеток, сегодня {today_kwh:.1f} кВт·ч"
    N.report_run(n, cfg.notion_control_page, datetime.now(cfg.timezone), status)
    log.info("notion: %d day row(s) written", written)
    return status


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
    server_mode = bool(cfg.server_url and cfg.ingest_token)
    try:
        result = run_server_mode(cfg, args.force) if server_mode else run_local_mode(cfg, args.force)
        log.info("done: %s", result)
    except Exception as exc:
        log.exception("collector failed")
        if cfg.notion_token and not server_mode:
            try:
                N.report_run(N.Notion(cfg.notion_token), cfg.notion_control_page,
                             datetime.now(cfg.timezone), f"Ошибка: {exc}")
            except Exception:
                pass
        sys.exit(1)
    finally:
        LOCK_FILE.unlink(missing_ok=True)
        self_update()


if __name__ == "__main__":
    main()
