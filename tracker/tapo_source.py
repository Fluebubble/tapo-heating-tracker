"""Reads hourly energy history from Tapo P110/P115 plugs on the local network."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from tapo import ApiClient
from tapo.requests import EnergyDataInterval

log = logging.getLogger(__name__)

ENERGY_MODELS = {"P110", "P110M", "P115"}
HISTORY_DAYS = 7  # the library allows at most 8 days (inclusive) per hourly request


@dataclass
class PlugReading:
    device_id: str
    nickname: str
    model: str
    ip: str
    hourly: list[tuple[datetime, int]]  # (start of hour, UTC-aware), Wh
    current_power_w: int | None
    daily: list[tuple[str, int]] = field(default_factory=list)  # (local date, Wh), ~3 months


async def _read_plug(client: ApiClient, ip: str) -> PlugReading:
    plug = await client.p115(ip)
    info = await plug.get_device_info()
    tz = (await plug.get_timezone()).timezone
    end = datetime.now(tz).date()
    start = end - timedelta(days=HISTORY_DAYS)
    data = await plug.get_energy_data(EnergyDataInterval.Hourly, start, end, timezone=tz)
    hourly = [(e.start_date_time, e.energy) for e in data.entries if e.energy is not None]
    try:
        power = (await plug.get_current_power()).current_power
    except Exception:  # not essential
        power = None
    daily: list[tuple[str, int]] = []
    try:  # daily totals for this and the previous quarter (the plug keeps ~3 months)
        q_start = date(end.year, 3 * ((end.month - 1) // 3) + 1, 1)
        prev = q_start - timedelta(days=1)
        starts = [date(prev.year, 3 * ((prev.month - 1) // 3) + 1, 1), q_start]
        for st in starts:
            res = await plug.get_energy_data(EnergyDataInterval.Daily, st, timezone=tz)
            for e in res.entries:
                if e.energy is not None and e.energy > 0:
                    daily.append((e.start_date_time.astimezone(tz).date().isoformat(), e.energy))
    except Exception as exc:
        log.warning("daily data of %s failed: %s", ip, exc)
    return PlugReading(info.device_id, info.nickname, info.model, ip, hourly, power, daily)


async def discover(client: ApiClient, target: str) -> dict[str, str]:
    """Returns {ip: nickname} of energy-monitoring plugs answering on the network."""
    found: dict[str, str] = {}
    async for maybe in await client.discover_devices(target, timeout_s=8):
        try:
            dev = maybe.get()
        except Exception as exc:
            log.warning("discovery: device skipped: %s", exc)
            continue
        if dev.model in ENERGY_MODELS:
            found[dev.address[0]] = dev.nickname
    log.info("discovery found %d plug(s)", len(found))
    return found


async def read_all(
    username: str,
    password: str,
    known_ips: list[str],
    expected_count: int,
    discovery_target: str,
) -> list[PlugReading]:
    """Reads every plug. Tries the known IPs first and runs a network discovery
    only when some plug could not be reached (e.g. the router gave it a new IP)."""
    client = ApiClient(username, password, timeout_s=15)
    readings: dict[str, PlugReading] = {}
    failed: list[str] = []

    for ip in dict.fromkeys(known_ips):
        try:
            r = await _read_plug(client, ip)
            readings[r.device_id] = r
        except Exception as exc:
            log.warning("plug %s not reachable: %s", ip, exc)
            failed.append(ip)

    if failed or len(readings) < expected_count:
        for ip in await discover(client, discovery_target):
            if any(r.ip == ip for r in readings.values()):
                continue
            try:
                r = await _read_plug(client, ip)
                readings[r.device_id] = r
            except Exception as exc:
                log.warning("plug %s (discovered) failed: %s", ip, exc)

    return list(readings.values())


