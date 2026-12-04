"""Telegram bot, run on a schedule by GitHub Actions (no server needed).

    python -m tracker.bot poll      # answer pending messages, then exit
    python -m tracker.bot summary   # send yesterday's summary to the allowed chats

Each run fetches the pending updates with getUpdates, handles them and confirms
them, so the bot keeps no state of its own. Replies arrive with the next
scheduled run (GitHub schedules are best-effort, usually every 5-15 minutes).
"""

from __future__ import annotations

import json
import re
import sys
import urllib.request
from collections import defaultdict
from datetime import date, datetime, timedelta

from . import notion as N
from .config import Config, load_config
from .net import prefer_ipv4

BTN_ON = "▶️ Включить сбор"
BTN_OFF = "⏸ Выключить сбор"
BTN_TODAY = "📊 Сегодня"
BTN_WEEK = "📅 Неделя"
BTN_STATUS = "ℹ️ Статус"
KEYBOARD = {
    "keyboard": [[BTN_TODAY, BTN_WEEK], [BTN_ON, BTN_OFF], [BTN_STATUS]],
    "resize_keyboard": True,
    "is_persistent": True,
}

HEATER_ALIASES = {
    "спальня": "Спальня", "моя": "Спальня", "я": "Спальня", "моя комната": "Спальня",
    "алик": "Алик", "сосед": "Алик",
    "кухня": "Кухня",
    "туалет": "Туалет", "ванная": "Туалет",
}
MODE_ALIASES = {
    "eco": "Eco", "эко": "Eco",
    "comfort": "Comfort", "комфорт": "Comfort",
    "auto": "AUTO", "авто": "AUTO",
    "frost": "Frost", "мороз": "Frost", "защита": "Frost",
    "off": "Off", "выкл": "Off",
}

HELP = (
    "Я записываю настройки батарей и показываю расход.\n\n"
    "<b>Настройка батареи</b>: <code>кухня 18 eco</code> или <code>/set спальня 17 auto</code>\n"
    "<b>Температура в комнате</b>: <code>комната спальня 19.5</code> или <code>/room кухня 20</code>\n"
    "Батареи: спальня, алик, кухня, туалет. Режимы: eco, comfort, auto, frost, off.\n\n"
    "/today — расход за сегодня и вчера\n/week — за 7 дней\n"
    "/on, /off — включить или выключить автосбор\n/status — состояние сборщика"
)


class Telegram:
    def __init__(self, token: str):
        self.base = f"https://api.telegram.org/bot{token}"

    def call(self, method: str, **params) -> dict:
        req = urllib.request.Request(
            f"{self.base}/{method}",
            data=json.dumps(params).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.load(resp)
        if not data.get("ok"):
            raise RuntimeError(f"Telegram {method} failed")
        return data["result"]

    def send(self, chat_id: int, text: str) -> None:
        self.call("sendMessage", chat_id=chat_id, text=text, parse_mode="HTML", reply_markup=KEYBOARD)


def fmt_num(v: float | None, unit: str = "", digits: int = 1) -> str:
    return "—" if v is None else f"{v:.{digits}f}{unit}".replace(".", ",")


def days_rows(n: N.Notion, cfg: Config, since: date) -> list[dict]:
    return n.query(
        cfg.notion_days_ds,
        {"property": N.P_DATE, "date": {"on_or_after": since.isoformat()}},
        [{"property": N.P_DATE, "direction": "ascending"}],
    )


WEEKDAYS = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]


def report_days(n: N.Notion, cfg: Config, since: date, title: str, until: date | None = None) -> str:
    rows = days_rows(n, cfg, since)
    if until:
        rows = [r for r in rows if (d := N.read_date(r, N.P_DATE)) and d.date() <= until]
    if not rows:
        return f"{title}\nДанных пока нет. Сборщик на ПК ещё не присылал их в Notion."
    per_day: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        d = N.read_date(r, N.P_DATE)
        per_day[d.date().isoformat() if d else "?"].append(r)
    lines = [title]
    total_kwh = total_eur = 0.0
    for day in sorted(per_day):
        items = per_day[day]
        kwh = sum(N.read_number(r, N.P_KWH) or 0 for r in items)
        eur = sum(N.read_number(r, N.P_COST) or 0 for r in items)
        total_kwh += kwh
        total_eur += eur
        out = N.read_number(items[0], N.P_OUT_AVG)
        lines.append(
            f"\n<b>{WEEKDAYS[date.fromisoformat(day).weekday()]} {date.fromisoformat(day).strftime('%d.%m')}</b> · улица {fmt_num(out, ' °C')} · "
            f"{fmt_num(kwh, ' кВт·ч')} · {fmt_num(eur, ' €', 2)}"
        )
        for r in sorted(items, key=lambda r: -(N.read_number(r, N.P_KWH) or 0)):
            setting = ""
            set_c, mode = N.read_number(r, N.P_SET_C), N.read_select(r, N.P_MODE)
            if set_c is not None or mode:
                setting = f" ({fmt_num(set_c, '°') if set_c is not None else ''}{' ' + mode if mode else ''})"
            lines.append(f"  {N.read_select(r, N.P_HEATER)}: {fmt_num(N.read_number(r, N.P_KWH), ' кВт·ч')}{setting}")
    if len(per_day) > 1:
        lines.append(f"\n<b>Итого:</b> {fmt_num(total_kwh, ' кВт·ч')} · {fmt_num(total_eur, ' €', 2)}")
    return "\n".join(lines)


def status_text(n: N.Notion, cfg: Config) -> str:
    page = n.get_page(cfg.notion_control_page)
    enabled = N.read_checkbox(page, N.P_ENABLED)
    last = N.read_date(page, N.P_LAST_RUN)
    last_s = last.astimezone(cfg.timezone).strftime("%d.%m %H:%M") if last else "ещё не было"
    return (
        f"Автосбор: <b>{'включён ▶️' if enabled else 'выключен ⏸'}</b>\n"
        f"Последний сбор: {last_s}\n{N.read_text(page, N.P_STATUS)}"
    )


def parse_heater(word: str) -> str | None:
    return HEATER_ALIASES.get(word.lower())


def log_setting(n: N.Notion, cfg: Config, heater: str, set_c=None, mode=None, room_c=None) -> None:
    now = datetime.now(cfg.timezone)
    parts = [heater]
    if set_c is not None:
        parts.append(f"{set_c:g} °C")
    if mode:
        parts.append(mode)
    if room_c is not None:
        parts.append(f"в комнате {room_c:g} °C")
    props = {
        N.P_TITLE_LOG: N.title(" · ".join(parts)),
        N.P_WHEN: N.date_prop(now.isoformat(timespec="seconds")),
        N.P_HEATER: N.select(heater),
        N.P_SOURCE: N.select("Telegram"),
    }
    if set_c is not None:
        props[N.P_SET_C] = N.number(set_c)
    if mode:
        props[N.P_MODE] = N.select(mode)
    if room_c is not None:
        props[N.P_ROOM_C] = N.number(room_c)
    n.create_page(cfg.notion_settings_ds, props)


NUM = r"(-?\d+(?:[.,]\d+)?)"


def handle(text: str, n: N.Notion, cfg: Config) -> str:
    t = text.strip()
    low = t.lower()
    cmd = low.split()[0] if low else ""
    today = datetime.now(cfg.timezone).date()

    if cmd in ("/start", "/help", "помощь"):
        return HELP
    if cmd == "/on" or t == BTN_ON:
        N.set_enabled(n, cfg.notion_control_page, True)
        return "Автосбор <b>включён</b> ▶️. Сборщик на ПК заберёт данные при следующем запуске."
    if cmd == "/off" or t == BTN_OFF:
        N.set_enabled(n, cfg.notion_control_page, False)
        return ("Автосбор <b>выключен</b> ⏸. Розетки продолжают хранить историю ~7 дней, "
                "после включения пропуска не будет, если уложиться в этот срок.")
    if cmd == "/status" or t == BTN_STATUS:
        return status_text(n, cfg)
    if cmd == "/today" or t == BTN_TODAY:
        return report_days(n, cfg, today - timedelta(days=1), "📊 <b>Вчера и сегодня</b>")
    if cmd == "/week" or t == BTN_WEEK:
        return report_days(n, cfg, today - timedelta(days=6), "📅 <b>Последние 7 дней</b>")

    # room temperature: "/room кухня 19.5" or "комната кухня 19.5"
    m = re.fullmatch(rf"(?:/room|комната)\s+(\S+)\s+{NUM}", low)
    if m:
        heater = parse_heater(m.group(1))
        if not heater:
            return f"Не знаю батарею «{m.group(1)}». Есть: спальня, алик, кухня, туалет."
        room = float(m.group(2).replace(",", "."))
        log_setting(n, cfg, heater, room_c=room)
        return f"Записал: {heater}, в комнате {fmt_num(room, ' °C')}."

    # heater setting: "/set кухня 18 eco", "кухня 18 eco", "кухня eco", "кухня 18"
    m = re.fullmatch(rf"(?:/set\s+)?(\S+)(?:\s+{NUM})?(?:\s+(\S+))?", low)
    if m and parse_heater(m.group(1)) and (m.group(2) or m.group(3)):
        heater = parse_heater(m.group(1))
        set_c = float(m.group(2).replace(",", ".")) if m.group(2) else None
        mode = None
        if m.group(3):
            mode = MODE_ALIASES.get(m.group(3))
            if not mode:
                return f"Не знаю режим «{m.group(3)}». Есть: eco, comfort, auto, frost, off."
        log_setting(n, cfg, heater, set_c=set_c, mode=mode)
        desc = " ".join(x for x in [fmt_num(set_c, ' °C') if set_c is not None else "", mode or ""] if x)
        return f"Записал: {heater} → {desc}. С сегодняшнего дня это будет в таблице «Дни»."

    return "Не понял. " + HELP


def poll(cfg: Config) -> None:
    tg = Telegram(cfg.telegram_token)
    n = N.Notion(cfg.notion_token)
    updates = tg.call("getUpdates", timeout=0, allowed_updates=["message"])
    if not updates:
        return
    for u in updates:
        msg = u.get("message") or {}
        chat_id = (msg.get("chat") or {}).get("id")
        text = msg.get("text")
        if chat_id is None or not text:
            continue
        if chat_id not in cfg.telegram_chat_ids:
            tg.call("sendMessage", chat_id=chat_id,
                    text=f"Нет доступа. Ваш chat id: {chat_id} — добавьте его в секрет TELEGRAM_ALLOWED_CHAT_IDS.")
            continue
        try:
            reply = handle(text, n, cfg)
        except Exception as exc:  # keep going with the other messages
            reply = f"Ошибка: {type(exc).__name__}"
            print(f"error handling a message: {exc}", file=sys.stderr)
        tg.send(chat_id, reply)
    # confirm everything handled so far
    tg.call("getUpdates", offset=updates[-1]["update_id"] + 1, timeout=0, limit=1)
    print(f"handled {len(updates)} update(s)")


def summary(cfg: Config) -> None:
    tg = Telegram(cfg.telegram_token)
    n = N.Notion(cfg.notion_token)
    yesterday = datetime.now(cfg.timezone).date() - timedelta(days=1)
    text = report_days(n, cfg, yesterday, "☀️ <b>Сводка за вчера</b>", until=yesterday)
    rows = [r for r in days_rows(n, cfg, yesterday.replace(day=1))
            if (d := N.read_date(r, N.P_DATE)) and d.date() <= yesterday]
    month_kwh = sum(N.read_number(r, N.P_KWH) or 0 for r in rows)
    month_eur = sum(N.read_number(r, N.P_COST) or 0 for r in rows)
    text += f"\n\n<b>С начала месяца:</b> {fmt_num(month_kwh, ' кВт·ч')} · {fmt_num(month_eur, ' €', 2)}"
    text += "\n\n" + status_text(n, cfg)
    for chat_id in cfg.telegram_chat_ids:
        tg.send(chat_id, text)
    print("summary sent")


def main() -> None:
    prefer_ipv4()
    cfg = load_config()
    mode = sys.argv[1] if len(sys.argv) > 1 else "poll"
    if not cfg.telegram_token or not cfg.notion_token:
        sys.exit("TELEGRAM_BOT_TOKEN and NOTION_TOKEN are required")
    {"poll": poll, "summary": summary}[mode](cfg)


if __name__ == "__main__":
    main()
