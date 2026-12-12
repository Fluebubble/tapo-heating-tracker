"""Telegram bot (webhook mode): menu keyboard, inline buttons, charts.

Every update is handled within the web request that Telegram sends, so answers are instant.
Multi-step inputs (tariff price, meter reading, exact temperature) keep a small per-chat
state in the SQLite key/value table.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import date, datetime, timedelta

from tracker import notion as N
from tracker.config import Config
from tracker.db import Store

from . import charts, core, reports
from .telegram import Telegram

log = logging.getLogger("server.bot")

B_SET, B_ROOM = "🔥 Настройка", "🌡 Комната"
B_CHARTS, B_NOW = "📊 Графики", "⚡ Сейчас"
B_SUMMARY, B_FORECAST = "📅 Сводка", "🔮 Прогноз"
B_TARIFF, B_METER = "💶 Тариф", "🧮 Счётчик"
B_NEIGHBOR, B_AUTO = "👥 Сосед", "⚙️ Автосбор"
MENU = {
    "keyboard": [[B_SET, B_ROOM], [B_CHARTS, B_NOW], [B_SUMMARY, B_FORECAST], [B_TARIFF, B_METER],
                 [B_NEIGHBOR, B_AUTO]],
    "resize_keyboard": True,
    "is_persistent": True,
}
MODES = ["Eco", "Comfort", "AUTO", "Frost", "Off"]
HEATER_ALIASES = {
    "спальня": "Спальня", "моя": "Спальня", "алик": "Алик", "сосед": "Алик",
    "кухня": "Кухня", "туалет": "Туалет", "ванная": "Туалет",
}
MODE_ALIASES = {"eco": "Eco", "эко": "Eco", "comfort": "Comfort", "комфорт": "Comfort", "auto": "AUTO",
                "авто": "AUTO", "frost": "Frost", "мороз": "Frost", "off": "Off", "выкл": "Off"}
NUM = r"(-?\d+(?:[.,]\d+)?)"

HELP = (
    "Кнопки внизу — основное меню.\n\n"
    "<b>🔥 Настройка</b> — выбрать батарею, градусы и режим. Действует до следующего изменения.\n"
    "<b>🌡 Комната</b> — записать температуру по термометру.\n"
    "<b>📊 Графики</b> — по часам, по дням, расход и погода, до/после смены настройки.\n"
    "<b>💶 Тариф</b> — цена за кВт·ч и Grundpreis, суммы пересчитываются.\n"
    "<b>🧮 Счётчик</b> — показания Stromzähler и доля батарей в общем расходе.\n\n"
    "Можно и текстом: <code>кухня 18 eco</code>, <code>комната спальня 19.5</code>."
)


def kb(rows: list[list[tuple[str, str]]]) -> dict:
    return {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in row] for row in rows]}


class Bot:
    def __init__(self, c: Config):
        self.c = c
        self.tg = Telegram(c.telegram_token)
        self.heaters = [h.name for h in c.heaters]

    # ---------- state ----------
    def _state(self, s: Store, chat: int) -> dict:
        raw = s.get(f"state:{chat}")
        return json.loads(raw) if raw else {}

    def _set_state(self, s: Store, chat: int, state: dict | None) -> None:
        s.set(f"state:{chat}", json.dumps(state or {}))
        s.con.commit()

    # ---------- entry point ----------
    def handle(self, update: dict) -> None:
        if "callback_query" in update:
            cq = update["callback_query"]
            chat = cq["message"]["chat"]["id"]
            if not self._allowed(chat):
                return
            self.tg.answer(cq["id"])
            with core.store() as s:
                self.on_callback(s, chat, cq["message"]["message_id"], cq.get("data", ""))
            return
        msg = update.get("message") or {}
        chat = (msg.get("chat") or {}).get("id")
        text = (msg.get("text") or "").strip()
        if chat is None or not text:
            return
        if not self._allowed(chat):
            self.tg.send(chat, f"Нет доступа. Ваш chat id: {chat}")
            return
        with core.store() as s:
            self.on_text(s, chat, text)

    def _allowed(self, chat: int) -> bool:
        return chat in self.c.telegram_chat_ids

    # ---------- text messages ----------
    def on_text(self, s: Store, chat: int, text: str) -> None:
        c, low = self.c, text.lower()
        state = self._state(s, chat)
        if state and not text.startswith("/") and text not in sum(MENU["keyboard"], []):
            if self.on_state_input(s, chat, state, text):
                return
        self._set_state(s, chat, None)

        if low in ("/start", "/help", "помощь", "/menu"):
            return self.tg.send(chat, HELP, MENU)
        if text == B_SET or low == "/set":
            return self.tg.send(chat, reports.settings_text(c) + "\n\nКакую батарею настроить?", self.kb_heaters("set"))
        if text == B_ROOM or low == "/room":
            return self.tg.send(chat, "🌡 Температура в какой комнате?", self.kb_heaters("room"))
        if text == B_CHARTS or low == "/charts":
            return self.tg.send(chat, "📊 Какой график?", self.kb_charts())
        if text == B_NOW or low == "/now":
            return self.tg.send(chat, reports.now_text(c, s), MENU)
        if text == B_SUMMARY or low in ("/today", "/summary"):
            return self.tg.send(chat, reports.period_text(c, s, "today"), self.kb_summary())
        if low == "/week":
            return self.tg.send(chat, reports.period_text(c, s, "week"), self.kb_summary())
        if text == B_FORECAST or low == "/forecast":
            return self.tg.send(chat, reports.forecast_text(c, s), MENU)
        if text == B_TARIFF or low == "/tariff":
            return self.tg.send(chat, reports.tariff_text(c), kb([[("Изменить цену за кВт·ч", "tar:price")],
                                                                 [("Изменить Grundpreis", "tar:base")]]))
        if text == B_METER or low == "/meter":
            return self.tg.send(chat, reports.meter_text(c, s), kb([[("Ввести показание", "meter:new")]]))
        if text == B_NEIGHBOR or low == "/neighbor":
            return self.tg.send(chat, reports.neighbor_text(c, s), MENU)
        if text == B_AUTO or low == "/status":
            return self.tg.send(chat, reports.status_text(c, s), self.kb_auto())
        if low == "/on":
            return self.set_auto(chat, True)
        if low == "/off":
            return self.set_auto(chat, False)

        # free text: "комната кухня 19.5" / "кухня 18 eco"
        m = re.fullmatch(rf"(?:/room|комната)\s+(\S+)\s+{NUM}", low)
        if m and HEATER_ALIASES.get(m.group(1)):
            self.save_setting(HEATER_ALIASES[m.group(1)], room_c=float(m.group(2).replace(",", ".")))
            return self.tg.send(chat, f"Записал: {HEATER_ALIASES[m.group(1)]}, в комнате {m.group(2)} °C.", MENU)
        m = re.fullmatch(rf"(?:/set\s+)?(\S+)(?:\s+{NUM})?(?:\s+(\S+))?", low)
        if m and HEATER_ALIASES.get(m.group(1)) and (m.group(2) or m.group(3)):
            mode = MODE_ALIASES.get(m.group(3) or "", None)
            if m.group(3) and not mode:
                return self.tg.send(chat, f"Не знаю режим «{m.group(3)}». Есть: eco, comfort, auto, frost, off.")
            set_c = float(m.group(2).replace(",", ".")) if m.group(2) else None
            heater = HEATER_ALIASES[m.group(1)]
            self.save_setting(heater, set_c=set_c, mode=mode)
            return self.tg.send(chat, f"Записал: {heater} → {core.setting_label(set_c, mode)}.", MENU)
        return self.tg.send(chat, "Не понял. " + HELP, MENU)

    def on_state_input(self, s: Store, chat: int, state: dict, text: str) -> bool:
        m = re.fullmatch(NUM, text.strip().replace(" ", ""))
        if not m:
            self.tg.send(chat, "Нужно число, например <code>19.5</code>. Или нажмите любую кнопку меню.")
            return True
        value = float(m.group(1).replace(",", "."))
        kind = state.get("kind")
        if kind == "room":
            heater = self.heaters[state["h"]]
            self.save_setting(heater, room_c=value)
            self._set_state(s, chat, None)
            self.tg.send(chat, f"Записал: {heater}, в комнате {reports.num(value, ' °C')}.", MENU)
        elif kind == "settemp":
            self._set_state(s, chat, None)
            self.tg.send(chat, f"{self.heaters[state['h']]}: {value:g}°. Режим?", self.kb_modes(state["h"], f"{value:g}"))
        elif kind in ("tar_price", "tar_base"):
            if kind == "tar_price" and not 0.05 <= value <= 2:
                self.tg.send(chat, "Цена выглядит странно. Пример: <code>0.3512</code> (€ за кВт·ч).")
                return True
            self._set_state(s, chat, {"kind": "tar_from", "field": kind, "value": value})
            t = core.today(self.c)
            self.tg.send(chat, "С какой даты действует?", kb([
                [("С сегодня", f"tarfrom:{t.isoformat()}"), ("С 1-го числа", f"tarfrom:{t.replace(day=1).isoformat()}")],
                [("С начала учёта (пересчитать всё)", "tarfrom:all")]]))
        elif kind == "meter":
            self.save_meter(value)
            self._set_state(s, chat, None)
            self.tg.send(chat, reports.meter_text(self.c, s), MENU)
        else:
            return False
        return True

    # ---------- inline buttons ----------
    def on_callback(self, s: Store, chat: int, msg_id: int, data: str) -> None:
        c = self.c
        parts = data.split(":")
        head = parts[0]
        t = core.today(c)

        if head == "set":  # set:<h> | set:<h>:<temp> | set:<h>:<temp>:<mode>
            h = int(parts[1])
            name = self.heaters[h]
            if len(parts) == 2:
                cur = core.current_settings(c).get(name, (None, None, None))
                return self.tg.edit(chat, msg_id, f"🔥 <b>{name}</b> (сейчас {core.setting_label(cur[0], cur[1])})\n"
                                                  "Сколько градусов?", self.kb_temps(h))
            if parts[2] == "custom":
                self._set_state(s, chat, {"kind": "settemp", "h": h})
                return self.tg.edit(chat, msg_id, f"🔥 {name}: пришлите градусы числом, например <code>17.5</code>")
            if len(parts) == 3:
                label = "без изменения градусов" if parts[2] == "-" else f"{parts[2]}°"
                return self.tg.edit(chat, msg_id, f"🔥 <b>{name}</b>: {label}. Режим?", self.kb_modes(h, parts[2]))
            set_c = None if parts[2] == "-" else float(parts[2])
            mode = None if parts[3] == "-" else parts[3]
            if set_c is None and mode is None:
                return self.tg.edit(chat, msg_id, "Ничего не изменилось.")
            self.save_setting(name, set_c=set_c, mode=mode)
            return self.tg.edit(chat, msg_id, f"✅ Записал: <b>{name}</b> → {core.setting_label(set_c, mode)} "
                                              f"с {datetime.now(c.timezone).strftime('%d.%m %H:%M')}.\n"
                                              "Действует до следующего изменения.")

        if head == "room":  # room:<h> | room:<h>:<value> | room:<h>:custom
            h = int(parts[1])
            name = self.heaters[h]
            if len(parts) == 2:
                rows = [[(f"{v}°", f"room:{h}:{v}") for v in range(r, r + 5)] for r in (15, 20)]
                rows.append([("✏️ Точнее (19.5)", f"room:{h}:custom")])
                return self.tg.edit(chat, msg_id, f"🌡 <b>{name}</b>: сколько показывает термометр?", kb(rows))
            if parts[2] == "custom":
                self._set_state(s, chat, {"kind": "room", "h": h})
                return self.tg.edit(chat, msg_id, f"🌡 {name}: пришлите температуру числом, например <code>19.5</code>")
            self.save_setting(name, room_c=float(parts[2]))
            return self.tg.edit(chat, msg_id, f"✅ Записал: {name}, в комнате {parts[2]} °C.")

        if head == "ch":  # charts
            kind = parts[1]
            if kind == "heater":
                return self.tg.edit(chat, msg_id, "По какой батарее?", self.kb_heaters("chh"))
            if kind == "ba":
                return self.tg.edit(chat, msg_id, "До/после смены настройки — какая батарея?", self.kb_heaters("chba"))
            return self.send_chart(s, chat, kind)
        if head == "chh":  # chh:<h> -> choose day
            h = int(parts[1])
            return self.tg.edit(chat, msg_id, f"📊 {self.heaters[h]}: за какой день?", kb([
                [("Сегодня", f"chd:{h}:0"), ("Вчера", f"chd:{h}:1"), ("Позавчера", f"chd:{h}:2")]]))
        if head == "chd":
            h, back = int(parts[1]), int(parts[2])
            return self.send_chart(s, chat, "day", heater=self.heaters[h], day=t - timedelta(days=back))
        if head == "chba":
            return self.send_before_after(s, chat, self.heaters[int(parts[1])])

        if head == "sum":
            return self.tg.edit(chat, msg_id, reports.period_text(c, s, parts[1]), self.kb_summary())
        if head == "auto":
            return self.set_auto(chat, parts[1] == "on", msg_id)
        if head == "tar":
            self._set_state(s, chat, {"kind": "tar_price" if parts[1] == "price" else "tar_base"})
            prompt = ("Пришлите цену за кВт·ч в евро, например <code>0.3512</code>" if parts[1] == "price"
                      else "Пришлите Grundpreis в евро в месяц, например <code>12.50</code>")
            return self.tg.edit(chat, msg_id, "💶 " + prompt)
        if head == "tarfrom":
            state = self._state(s, chat)
            if state.get("kind") != "tar_from":
                return self.tg.edit(chat, msg_id, "Начните заново: 💶 Тариф.")
            since = (core.store_oldest_day(c, s) if parts[1] == "all" else date.fromisoformat(parts[1]))
            self.save_tariff(since, state["field"], state["value"])
            self._set_state(s, chat, None)
            return self.tg.edit(chat, msg_id, "✅ Тариф сохранён.\n\n" + reports.tariff_text(c) + "\n\n"
                                + reports.forecast_text(c, s))
        if head == "meter":
            self._set_state(s, chat, {"kind": "meter"})
            return self.tg.edit(chat, msg_id, "🧮 Пришлите показание счётчика (кВт·ч), например <code>45231.7</code>")

    # ---------- actions ----------
    def send_chart(self, s: Store, chat: int, kind: str, heater: str | None = None, day: date | None = None) -> None:
        c = self.c
        t = core.today(c)
        self.tg.action(chat)
        if kind in ("today", "yesterday", "day"):
            d = day or (t if kind == "today" else t - timedelta(days=1))
            png = charts.day_hourly(c, s, d, core.settings_log(c), heater)
            caption = f"📊 {heater or 'Все батареи'}, {d.strftime('%d.%m')}: по часам" + (
                ", фон — заданный режим" if heater else "")
        elif kind in ("7", "30"):
            items = core.summaries(c, s, t - timedelta(days=int(kind) - 1), t)
            png = charts.days_bars(items, f"{kind} дней")
            caption = f"📊 {kind} дней по батареям"
        elif kind == "scatter":
            oldest = core.store_oldest_day(c, s)
            items = core.summaries(c, s, oldest, t - timedelta(days=1))
            png = charts.scatter_weather(items)
            caption = "📊 Каждая точка — сутки одной батареи. Форма точки — режим."
        else:
            return
        self.tg.photo(chat, png, caption, self.kb_charts())

    def send_before_after(self, s: Store, chat: int, heater: str) -> None:
        c = self.c
        entries = sorted((e for e in core.settings_log(c) if e.heater == heater and (e.set_c is not None or e.mode)),
                         key=lambda e: e.when)
        if not entries:
            return self.tg.send(chat, f"По батарее «{heater}» ещё нет записей в журнале настроек.", MENU)
        last = entries[-1]
        prev_set = prev_mode = None
        for e in entries[:-1]:
            prev_set = e.set_c if e.set_c is not None else prev_set
            prev_mode = e.mode or prev_mode
        after_set = last.set_c if last.set_c is not None else prev_set
        after_mode = last.mode or prev_mode
        self.tg.action(chat)
        start = last.when.date() - timedelta(days=14)
        items = core.summaries(c, s, max(start, core.store_oldest_day(c, s)), core.today(c) - timedelta(days=1))
        png, verdict = charts.before_after(heater, items, last.when.astimezone(c.timezone),
                                           core.setting_label(prev_set, prev_mode), core.setting_label(after_set, after_mode))
        self.tg.photo(chat, png, f"📊 {verdict}", self.kb_charts())

    def set_auto(self, chat: int, on: bool, msg_id: int | None = None) -> None:
        N.set_enabled(core.notion(self.c), self.c.notion_control_page, on)
        core.invalidate("enabled")
        text = ("Автосбор <b>включён</b> ▶️. ПК пришлёт данные при следующем запуске (каждые 15 минут)." if on else
                "Автосбор <b>выключен</b> ⏸. Розетки сами хранят ~7 дней истории — после включения пропусков не будет.")
        if msg_id:
            self.tg.edit(chat, msg_id, text, self.kb_auto())
        else:
            self.tg.send(chat, text, MENU)

    def save_setting(self, heater: str, set_c=None, mode=None, room_c=None) -> None:
        c = self.c
        now = datetime.now(c.timezone)
        parts = [heater]
        if set_c is not None or mode:
            parts.append(core.setting_label(set_c, mode))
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
        core.notion(c).create_page(c.notion_settings_ds, props)
        core.invalidate("settings")

    def save_tariff(self, since: date, field: str, value: float) -> None:
        c = self.c
        cur = core.tariffs(c).on(since)
        price = value if field == "tar_price" else cur.price
        base = value if field == "tar_base" else cur.base_month
        core.notion(c).create_page(c.notion_tariffs_ds, {
            N.P_TARIFF_TITLE: N.title(f"{price:g} €/кВт·ч с {since.strftime('%d.%m.%Y')}"),
            N.P_TARIFF_FROM: N.date_prop(since.isoformat()),
            N.P_TARIFF_PRICE: N.number(price),
            N.P_TARIFF_BASE: N.number(base),
        })
        core.invalidate("tariffs")

    def save_meter(self, value: float) -> None:
        c = self.c
        t = core.today(c)
        core.notion(c).create_page(c.notion_meter_ds, {
            N.P_METER_TITLE: N.title(f"{t.strftime('%d.%m.%Y')} · {value:g}"),
            N.P_METER_DATE: N.date_prop(t.isoformat()),
            N.P_METER_VALUE: N.number(value),
        })

    # ---------- keyboards ----------
    def kb_heaters(self, prefix: str) -> dict:
        rows, row = [], []
        for i, name in enumerate(self.heaters):
            row.append((name, f"{prefix}:{i}"))
            if len(row) == 2:
                rows.append(row)
                row = []
        if row:
            rows.append(row)
        return kb(rows)

    def kb_temps(self, h: int) -> dict:
        rows = [[(f"{v}°", f"set:{h}:{v}") for v in range(r, r + 4)] for r in (14, 18, 22)]
        rows.append([("✏️ Другое", f"set:{h}:custom"), ("Не менять", f"set:{h}:-")])
        return kb(rows)

    def kb_modes(self, h: int, temp: str) -> dict:
        rows = [[(m, f"set:{h}:{temp}:{m}") for m in MODES[:3]],
                [(m, f"set:{h}:{temp}:{m}") for m in MODES[3:]] + [("Не менять", f"set:{h}:{temp}:-")]]
        return kb(rows)

    def kb_charts(self) -> dict:
        return kb([
            [("Сегодня по часам", "ch:today"), ("Вчера по часам", "ch:yesterday")],
            [("По батарее + режим", "ch:heater"), ("7 дней", "ch:7"), ("30 дней", "ch:30")],
            [("Расход ↔ улица", "ch:scatter"), ("До / после настройки", "ch:ba")],
        ])

    def kb_summary(self) -> dict:
        return kb([[("Сегодня", "sum:today"), ("Вчера", "sum:yesterday")],
                   [("Неделя", "sum:week"), ("Месяц", "sum:month")]])

    def kb_auto(self) -> dict:
        return kb([[("▶️ Включить", "auto:on"), ("⏸ Выключить", "auto:off")]])
