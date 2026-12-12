"""Minimal Notion API client (standard library only) plus helpers for this project's databases."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from datetime import datetime
from typing import Any

API = "https://api.notion.com/v1"
VERSION = "2025-09-03"

# Property names used in the Notion databases (they are shown to the user in Russian).
P_TITLE_DAYS = "Запись"
P_DATE = "Дата"
P_HEATER = "Батарея"
P_KWH = "кВт·ч"
P_COST = "Стоимость"
P_OUT_AVG = "Улица Ø °C"
P_OUT_MIN = "Улица мин °C"
P_OUT_MAX = "Улица макс °C"
P_OUT_RANGE = "Улица диапазон"
P_HDD = "Градусо-день"
P_KWH_PER_HDD = "кВт·ч на ГД"
P_SET_C = "Задано °C"
P_MODE = "Режим"
P_ROOM_C = "Комната °C"
P_HOURS = "Часов с данными"
P_KEY = "Ключ"

P_TITLE_LOG = "Запись"
P_WHEN = "Когда"
P_SOURCE = "Источник"

P_ENABLED = "Автосбор включён"
P_LAST_RUN = "Последний сбор"
P_STATUS = "Статус"


class NotionError(RuntimeError):
    pass


class Notion:
    def __init__(self, token: str):
        if not token:
            raise NotionError("NOTION_TOKEN is not set")
        self.token = token

    def _request(self, method: str, path: str, body: dict | None = None) -> dict:
        data = json.dumps(body).encode() if body is not None else None
        for attempt in range(4):
            req = urllib.request.Request(
                f"{API}{path}",
                data=data,
                method=method,
                headers={
                    "Authorization": f"Bearer {self.token}",
                    "Notion-Version": VERSION,
                    "Content-Type": "application/json",
                },
            )
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    return json.load(resp)
            except urllib.error.HTTPError as exc:
                if exc.code in (429, 502, 503, 504) and attempt < 3:
                    time.sleep(float(exc.headers.get("Retry-After", 2 ** attempt)))
                    continue
                detail = exc.read().decode(errors="replace")[:500]
                raise NotionError(f"{method} {path} -> HTTP {exc.code}: {detail}") from None
        raise NotionError(f"{method} {path} failed")

    # generic
    def get_page(self, page_id: str) -> dict:
        return self._request("GET", f"/pages/{page_id}")

    def update_page(self, page_id: str, properties: dict) -> dict:
        return self._request("PATCH", f"/pages/{page_id}", {"properties": properties})

    def create_page(self, data_source_id: str, properties: dict) -> dict:
        return self._request(
            "POST",
            "/pages",
            {"parent": {"type": "data_source_id", "data_source_id": data_source_id}, "properties": properties},
        )

    def query(self, data_source_id: str, filter_: dict | None = None, sorts: list | None = None) -> list[dict]:
        results: list[dict] = []
        body: dict[str, Any] = {"page_size": 100}
        if filter_:
            body["filter"] = filter_
        if sorts:
            body["sorts"] = sorts
        while True:
            res = self._request("POST", f"/data_sources/{data_source_id}/query", body)
            results.extend(res["results"])
            if not res.get("has_more"):
                return results
            body["start_cursor"] = res["next_cursor"]


# property builders
def title(text: str) -> dict:
    return {"title": [{"text": {"content": text}}]}


def rich_text(text: str) -> dict:
    return {"rich_text": [{"text": {"content": text[:1900]}}] if text else []}


def number(value: float | None) -> dict:
    return {"number": value}


def select(name: str | None) -> dict:
    return {"select": {"name": name} if name else None}


def date_prop(value: str | None) -> dict:
    return {"date": {"start": value} if value else None}


def checkbox(value: bool) -> dict:
    return {"checkbox": value}


# property readers
def read_number(page: dict, name: str) -> float | None:
    prop = page["properties"].get(name)
    return prop.get("number") if prop else None


def read_select(page: dict, name: str) -> str | None:
    prop = page["properties"].get(name)
    return prop["select"]["name"] if prop and prop.get("select") else None


def read_date(page: dict, name: str) -> datetime | None:
    prop = page["properties"].get(name)
    if not prop or not prop.get("date"):
        return None
    return datetime.fromisoformat(prop["date"]["start"].replace("Z", "+00:00"))


def read_checkbox(page: dict, name: str) -> bool:
    prop = page["properties"].get(name)
    return bool(prop and prop.get("checkbox"))


def read_text(page: dict, name: str) -> str:
    prop = page["properties"].get(name)
    if not prop:
        return ""
    parts = prop.get("rich_text") or prop.get("title") or []
    return "".join(p.get("plain_text", "") for p in parts)


# control page (auto-collect switch)
def is_enabled(n: Notion, control_page: str) -> bool:
    return read_checkbox(n.get_page(control_page), P_ENABLED)


def set_enabled(n: Notion, control_page: str, enabled: bool) -> None:
    n.update_page(control_page, {P_ENABLED: checkbox(enabled)})


def report_run(n: Notion, control_page: str, when: datetime, status: str) -> None:
    n.update_page(control_page, {P_LAST_RUN: date_prop(when.isoformat(timespec="seconds")), P_STATUS: rich_text(status)})


# tariffs and meter readings
P_TARIFF_TITLE = "Тариф"
P_TARIFF_FROM = "С даты"
P_TARIFF_PRICE = "Цена €/кВт·ч"
P_TARIFF_BASE = "Grundpreis €/мес"
P_METER_TITLE = "Запись"
P_METER_DATE = "Дата"
P_METER_VALUE = "Показание кВт·ч"
