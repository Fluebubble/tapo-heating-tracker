"""Scheduled tasks, run by cron on the hosting every 10 minutes:

    python -m server.tasks tick      # weather, Notion sync, alerts, morning/evening/weekly messages
    python -m server.tasks setup     # register the Telegram webhook and the command list
    python -m server.tasks morning   # send a message type right now (also: evening, weekly)
"""

from __future__ import annotations

import logging
import sys
from datetime import datetime, timedelta, timezone
from logging.handlers import RotatingFileHandler

from tracker import notion as N
from tracker.config import DATA_DIR, Config
from tracker.db import Store, parse_utc
from tracker.net import prefer_ipv4
from tracker.sync import heater_devices, refresh

from . import core, reports
from .bot import MENU
from .telegram import Telegram

log = logging.getLogger("server.tasks")

MORNING = (7, 30)
EVENING = (18, 0)
WEEKLY = (6, 19, 0)  # Sunday 19:00


def broadcast(c: Config, text: str) -> None:
    tg = Telegram(c.telegram_token)
    for chat in c.telegram_chat_ids:
        try:
            tg.send(chat, text, MENU)
        except Exception:
            log.exception("send to %s failed", chat)


def once(s: Store, key: str, value: str) -> bool:
    """True the first time a (key, value) pair is seen — used to send each alert/message once."""
    if s.get(key) == value:
        return False
    s.set(key, value)
    s.con.commit()
    return True


def alerts(c: Config, s: Store) -> None:
    now = datetime.now(timezone.utc)
    for heater, hours, start in core.full_power_streaks(c, s):
        if once(s, f"alert:full:{heater}", start.isoformat()):
            broadcast(c, f"🔥 <b>{heater}</b> греет почти на полную уже {hours} ч подряд "
                         f"(с {start.astimezone(c.timezone).strftime('%H:%M')}). Не открыто ли окно?")
    last = s.get("last_ingest")
    if last:
        age = now - parse_utc(last)
        if age > timedelta(hours=6):
            if once(s, "alert:pc", last):
                broadcast(c, "💤 ПК не присылает данные больше 6 часов. Розетки хранят историю ~7 дней — "
                             "когда ПК включится, пропуски заполнятся сами.")
        else:
            for device_id, heater in heater_devices(c, s).items():
                seen = s.last_energy_utc(device_id)
                if seen and now - seen > timedelta(hours=c.alerts.plug_silent_hours + 1):
                    if once(s, f"alert:plug:{heater}", seen.isoformat()):
                        broadcast(c, f"🔌 Розетка «{heater}» не отвечает с "
                                     f"{seen.astimezone(c.timezone).strftime('%d.%m %H:%M')}. Проверьте Wi-Fi/питание.")


def frost_warning(c: Config) -> str | None:
    tomorrow = (datetime.now(c.timezone).date() + timedelta(days=1)).isoformat()
    day = next((d for d in core.forecast(c) if d["date"] == tomorrow), None)
    if day and day["min"] is not None and day["min"] <= c.alerts.frost_c:
        return (f"🥶 Завтра до {reports.num(day['min'], ' °C')} (днём до {reports.num(day['max'], ' °C')}). "
                "Батареи будут греть больше обычного. Если в комнате никого нет — Eco/Frost сэкономит.")
    return None


def tick(c: Config) -> None:
    with core.store() as s:
        try:
            core.update_weather(c, s)
        except Exception:
            log.exception("weather update failed")
        # Notion daily rows + status on the control page
        summaries, written = refresh(c, s, core.notion(c))
        last = s.get("last_ingest")
        today = core.today(c)
        status = (f"OK: {s.get('last_ingest_plugs') or 0}/{len(c.heaters)} розеток, "
                  f"сегодня {sum(x.kwh for x in summaries if x.day == today):.1f} кВт·ч")
        if last and once(s, "control_status", f"{last}|{status}"):
            N.report_run(core.notion(c), c.notion_control_page, parse_utc(last).astimezone(c.timezone), status)
        log.info("tick: %d Notion row(s) written", written)
        alerts(c, s)

        now = datetime.now(c.timezone)
        d = now.date().isoformat()
        if (now.hour, now.minute) >= MORNING and once(s, "sent:morning", d):
            broadcast(c, reports.morning_text(c, s))
        if (now.hour, now.minute) >= EVENING and once(s, "sent:evening", d):
            warning = frost_warning(c)
            if warning:
                broadcast(c, warning)
        if now.weekday() == WEEKLY[0] and (now.hour, now.minute) >= WEEKLY[1:] and once(s, "sent:weekly", d):
            broadcast(c, reports.weekly_text(c, s))


def setup(c: Config) -> None:
    tg = Telegram(c.telegram_token)
    url = f"{c.server_url}/tg/{c.webhook_secret}"
    tg.call("setWebhook", url=url, secret_token=c.webhook_secret,
            allowed_updates=["message", "callback_query"], drop_pending_updates=False)
    tg.call("setMyCommands", commands=[
        {"command": "start", "description": "Меню и помощь"},
        {"command": "now", "description": "Что греет сейчас"},
        {"command": "today", "description": "Сводка за сегодня"},
        {"command": "charts", "description": "Графики"},
        {"command": "forecast", "description": "Прогноз на месяц"},
        {"command": "set", "description": "Настройка батареи"},
        {"command": "tariff", "description": "Тариф"},
        {"command": "meter", "description": "Счётчик"},
        {"command": "status", "description": "Автосбор вкл/выкл"},
    ])
    with core.store() as s:  # don't fire today's scheduled messages right after the first deploy
        d = datetime.now(c.timezone).date().isoformat()
        for key in ("sent:morning", "sent:evening", "sent:weekly"):
            if not s.get(key):
                s.set(key, d)
        s.con.commit()
    info = tg.call("getWebhookInfo")
    print("webhook:", info.get("url", "").replace(c.webhook_secret, "***"), "pending:", info.get("pending_update_count"),
          "last error:", info.get("last_error_message"))


def main() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[RotatingFileHandler(DATA_DIR / "tasks.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8"),
                  logging.StreamHandler(sys.stdout)],
    )
    prefer_ipv4()
    c = core.cfg()
    cmd = sys.argv[1] if len(sys.argv) > 1 else "tick"
    try:
        if cmd == "tick":
            tick(c)
        elif cmd == "setup":
            setup(c)
        elif cmd in ("morning", "evening", "weekly"):
            with core.store() as s:
                text = {"morning": lambda: reports.morning_text(c, s),
                        "evening": lambda: frost_warning(c) or "Заморозков завтра не ожидается.",
                        "weekly": lambda: reports.weekly_text(c, s)}[cmd]()
            broadcast(c, text)
        else:
            sys.exit(f"unknown command {cmd}")
    except Exception:
        log.exception("task %s failed", cmd)
        sys.exit(1)


if __name__ == "__main__":
    main()
