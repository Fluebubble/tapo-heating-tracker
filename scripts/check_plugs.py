"""Step 1: connection check.

Finds the Tapo plugs on the local network, prints what each one reports
(current power, today / this month energy) and the hourly history the
plug still keeps (up to 8 days). Nothing is written anywhere except an
optional JSON dump in ./data for debugging.

Usage:
    python scripts/check_plugs.py
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

from dotenv import load_dotenv
from tapo import ApiClient
from tapo.requests import EnergyDataInterval

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"

# Models with energy monitoring that this project supports.
ENERGY_MODELS = {"P110", "P110M", "P115"}


def load_settings() -> tuple[str, str, str, list[str]]:
    load_dotenv(ROOT / ".env")
    username = os.getenv("TAPO_USERNAME", "").strip()
    password = os.getenv("TAPO_PASSWORD", "").strip()
    target = os.getenv("TAPO_DISCOVERY_TARGET", "255.255.255.255").strip()
    ips = [ip.strip() for ip in os.getenv("TAPO_PLUG_IPS", "").split(",") if ip.strip()]
    if not username or not password:
        sys.exit(
            "TAPO_USERNAME / TAPO_PASSWORD are missing. "
            "Copy .env.example to .env and fill them in (see README)."
        )
    return username, password, target, ips


async def discover(client: ApiClient, target: str) -> list[tuple[str, str, str]]:
    """Returns (ip, model, nickname) for every energy-monitoring plug found."""
    found: list[tuple[str, str, str]] = []
    print(f"Searching for Tapo devices via {target} (10 s)...")
    async for maybe in await client.discover_devices(target, timeout_s=10):
        try:
            device = maybe.get()
        except Exception as exc:  # a device answered but could not be read
            print(f"  ! device skipped: {exc}")
            continue
        ip = device.address[0]
        print(f"  - {device.nickname!r:28} {device.model:6} {ip}")
        if device.model in ENERGY_MODELS:
            found.append((ip, device.model, device.nickname))
    return found


async def check_plug(client: ApiClient, ip: str) -> dict:
    plug = await client.p115(ip)
    info = await plug.get_device_info()
    usage = await plug.get_energy_usage()
    power = await plug.get_current_power()
    tz = (await plug.get_timezone()).timezone

    end = date.today()
    start = end - timedelta(days=7)  # library limit: max 8 days, inclusive
    hourly = await plug.get_energy_data(EnergyDataInterval.Hourly, start, end, timezone=tz)

    per_day: dict[str, int] = defaultdict(int)
    hours_with_data = 0
    for entry in hourly.entries:
        if entry.energy is None:
            continue
        hours_with_data += 1
        local_day = entry.start_date_time.astimezone(tz).date().isoformat()
        per_day[local_day] += entry.energy

    return {
        "ip": ip,
        "nickname": info.nickname,
        "model": info.model,
        "firmware": info.fw_ver,
        "device_on": info.device_on,
        "current_power_w": power.current_power,
        "today_wh": usage.today_energy,
        "month_wh": usage.month_energy,
        "today_runtime_min": usage.today_runtime,
        "hourly_entries": len(hourly.entries),
        "hourly_entries_with_data": hours_with_data,
        "first_hour_utc": hourly.entries[0].start_date_time.isoformat() if hourly.entries else None,
        "daily_wh_from_hourly": dict(sorted(per_day.items())),
    }


def print_report(r: dict) -> None:
    print()
    print(f"=== {r['nickname']} ({r['model']}, {r['ip']}, fw {r['firmware']}) ===")
    print(f"  switched on      : {r['device_on']}")
    print(f"  power right now  : {r['current_power_w']} W")
    print(f"  today            : {r['today_wh'] / 1000:.2f} kWh ({r['today_runtime_min']} min on)")
    print(f"  this month       : {r['month_wh'] / 1000:.2f} kWh")
    print(f"  hourly history   : {r['hourly_entries_with_data']} of {r['hourly_entries']} hours, "
          f"from {r['first_hour_utc']} (UTC)")
    for day, wh in r["daily_wh_from_hourly"].items():
        print(f"    {day}: {wh / 1000:6.2f} kWh")


async def main() -> None:
    username, password, target, ips = load_settings()
    client = ApiClient(username, password, timeout_s=15)

    if not ips:
        ips = [ip for ip, _, _ in await discover(client, target)]
        if not ips:
            sys.exit(
                "\nNo P110/P115 plugs found. Check that this PC is on the same Wi-Fi "
                "as the plugs, or put the plug IPs into TAPO_PLUG_IPS in .env "
                "(Tapo app -> plug -> settings -> Device info)."
            )

    results = []
    for ip in ips:
        try:
            report = await check_plug(client, ip)
        except Exception as exc:
            print(f"\n!!! {ip}: {exc}")
            continue
        print_report(report)
        results.append(report)

    DATA_DIR.mkdir(exist_ok=True)
    out = DATA_DIR / "check_plugs_output.json"
    out.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nOK: {len(results)} plug(s) read. Raw output saved to {out}")
    print("Tip: add the IPs above to TAPO_PLUG_IPS in .env to skip the search next time.")


class _Tee:
    """Writes everything printed to the console into data/check_log.txt as well."""

    def __init__(self, *streams):
        self.streams = streams

    def write(self, text):
        for s in self.streams:
            s.write(text)
            s.flush()

    def flush(self):
        for s in self.streams:
            s.flush()


if __name__ == "__main__":
    if sys.platform == "win32":
        # Make Cyrillic plug names print correctly in the Windows console.
        sys.stdout.reconfigure(encoding="utf-8")
    DATA_DIR.mkdir(exist_ok=True)
    with open(DATA_DIR / "check_log.txt", "w", encoding="utf-8") as log:
        sys.stdout = _Tee(sys.__stdout__, log)
        try:
            asyncio.run(main())
        except SystemExit as exc:
            if exc.code and not isinstance(exc.code, int):
                print(exc.code)
            raise SystemExit(1 if exc.code else 0)
        finally:
            sys.stdout = sys.__stdout__
