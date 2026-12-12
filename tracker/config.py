"""Configuration: non-secret settings from config.json, secrets from .env / environment."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")  # early, so TRACKER_DATA_DIR from .env is honoured
# On the server the data lives outside the git checkout (TRACKER_DATA_DIR).
DATA_DIR = Path(os.getenv("TRACKER_DATA_DIR") or (ROOT / "data"))


@dataclass
class Heater:
    plug: str  # nickname of the Tapo plug, as shown in the Tapo app
    name: str  # name used in Notion / Telegram
    power_w: int | None = None
    shared_with: str | None = None  # e.g. "neighbor": costs are reported separately


@dataclass
class Alerts:
    full_power_hours: int = 4
    anomaly_factor: float = 1.5
    frost_c: float = -3
    plug_silent_hours: int = 3


@dataclass
class Config:
    latitude: float
    longitude: float
    timezone: ZoneInfo
    tariff_eur_per_kwh: float  # fallback when the Notion tariffs table is empty
    base_temperature_c: float
    heaters: list[Heater]
    notion_days_ds: str
    notion_settings_ds: str
    notion_control_page: str
    notion_tariffs_ds: str = ""
    notion_meter_ds: str = ""
    alerts: Alerts = field(default_factory=Alerts)
    server_url: str = ""
    ingest_token: str = ""
    webhook_secret: str = ""
    tapo_username: str = ""
    tapo_password: str = ""
    tapo_plug_ips: list[str] = field(default_factory=list)
    tapo_discovery_target: str = "255.255.255.255"
    notion_token: str = ""
    telegram_token: str = ""
    telegram_chat_ids: list[int] = field(default_factory=list)

    def heater_by_plug(self, nickname: str) -> Heater | None:
        for h in self.heaters:
            if h.plug.casefold() == nickname.casefold():
                return h
        return None

    def heater(self, name: str) -> Heater | None:
        for h in self.heaters:
            if h.name == name:
                return h
        return None


def load_config() -> Config:
    load_dotenv(ROOT / ".env")
    # optional second file kept next to the data (git-ignored), e.g. the server token on the PC
    load_dotenv(DATA_DIR / "server.env", override=True)
    raw = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    loc = raw["location"]
    tariff = os.getenv("TARIFF_EUR_PER_KWH") or raw["tariff_eur_per_kwh"]
    notion = raw["notion"]
    return Config(
        latitude=loc["latitude"],
        longitude=loc["longitude"],
        timezone=ZoneInfo(loc["timezone"]),
        tariff_eur_per_kwh=float(tariff),
        base_temperature_c=float(raw.get("heating_base_temperature_c", 18)),
        heaters=[Heater(**h) for h in raw["heaters"]],
        notion_days_ds=notion["days_data_source"],
        notion_settings_ds=notion["settings_log_data_source"],
        notion_control_page=notion["control_page"],
        notion_tariffs_ds=notion.get("tariffs_data_source", ""),
        notion_meter_ds=notion.get("meter_data_source", ""),
        alerts=Alerts(**raw.get("alerts", {})),
        server_url=(os.getenv("SERVER_URL") or raw.get("server", {}).get("url", "")).rstrip("/"),
        ingest_token=os.getenv("INGEST_TOKEN", "").strip(),
        webhook_secret=os.getenv("WEBHOOK_SECRET", "").strip(),
        tapo_username=os.getenv("TAPO_USERNAME", "").strip(),
        tapo_password=os.getenv("TAPO_PASSWORD", "").strip(),
        tapo_plug_ips=[s.strip() for s in os.getenv("TAPO_PLUG_IPS", "").split(",") if s.strip()],
        tapo_discovery_target=os.getenv("TAPO_DISCOVERY_TARGET", "255.255.255.255").strip()
        or "255.255.255.255",
        notion_token=os.getenv("NOTION_TOKEN", "").strip(),
        telegram_token=os.getenv("TELEGRAM_BOT_TOKEN", "").strip(),
        telegram_chat_ids=[
            int(s) for s in os.getenv("TELEGRAM_ALLOWED_CHAT_IDS", "").replace(" ", "").split(",") if s
        ],
    )
