"""Configuration: non-secret settings from config.json, secrets from .env / environment."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"


@dataclass
class Heater:
    plug: str  # nickname of the Tapo plug, as shown in the Tapo app
    name: str  # name used in Notion / Telegram
    power_w: int | None = None


@dataclass
class Config:
    latitude: float
    longitude: float
    timezone: ZoneInfo
    tariff_eur_per_kwh: float
    base_temperature_c: float
    heaters: list[Heater]
    notion_days_ds: str
    notion_settings_ds: str
    notion_control_page: str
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


def load_config() -> Config:
    load_dotenv(ROOT / ".env")
    raw = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    loc = raw["location"]
    tariff = os.getenv("TARIFF_EUR_PER_KWH") or raw["tariff_eur_per_kwh"]
    return Config(
        latitude=loc["latitude"],
        longitude=loc["longitude"],
        timezone=ZoneInfo(loc["timezone"]),
        tariff_eur_per_kwh=float(tariff),
        base_temperature_c=float(raw.get("heating_base_temperature_c", 18)),
        heaters=[Heater(**h) for h in raw["heaters"]],
        notion_days_ds=raw["notion"]["days_data_source"],
        notion_settings_ds=raw["notion"]["settings_log_data_source"],
        notion_control_page=raw["notion"]["control_page"],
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
