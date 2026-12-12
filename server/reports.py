"""Text reports for the bot and the scheduled messages."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from tracker import notion as N
from tracker.config import Config
from tracker.daily import DaySummary
from tracker.db import Store, parse_utc
from tracker.sync import heater_devices

from . import core

WEEKDAYS = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
MONTHS = ["", "январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август", "сентябрь",
          "октябрь", "ноябрь", "декабрь"]


def num(v: float | None, unit: str = "", digits: int = 1) -> str:
    return "—" if v is None else f"{v:.{digits}f}{unit}".replace(".", ",")


def day_title(d: date) -> str:
    return f"{WEEKDAYS[d.weekday()]} {d.strftime('%d.%m')}"


def days_text(items: list[DaySummary], title: str, per_heater: bool = True) -> str:
    if not items:
        return f"{title}\nДанных пока нет."
    lines = [title]
    groups = core.by_day(items)
    for d, xs in groups.items():
        kwh = sum(x.kwh for x in xs)
        eur = sum(x.cost_eur for x in xs)
        partial = " (день не закончился)" if any(x.hours_with_data < 24 for x in xs) else ""
        lines.append(f"\n<b>{day_title(d)}</b> · улица {num(xs[0].out_avg, ' °C')} · "
                     f"{num(kwh, ' кВт·ч')} · {num(eur, ' €', 2)}{partial}")
        if per_heater:
            for x in sorted(xs, key=lambda x: -x.kwh):
                lines.append(f"  {x.heater}: {num(x.kwh, ' кВт·ч')} ({core.setting_label(x.set_c, x.mode)})")
    if len(groups) > 1:
        lines.append(f"\n<b>Итого:</b> {num(sum(x.kwh for x in items), ' кВт·ч')} · "
                     f"{num(sum(x.cost_eur for x in items), ' €', 2)}")
        per = {}
        for x in items:
            per[x.heater] = per.get(x.heater, 0) + x.kwh
        lines.append(" · ".join(f"{h} {num(v, '')}" for h, v in sorted(per.items(), key=lambda kv: -kv[1])))
    return "\n".join(lines)


def period_text(c: Config, s: Store, kind: str) -> str:
    t = core.today(c)
    if kind == "today":
        return days_text(core.summaries(c, s, t, t), "📅 <b>Сегодня</b>")
    if kind == "yesterday":
        y = t - timedelta(days=1)
        return days_text(core.summaries(c, s, y, y), "📅 <b>Вчера</b>")
    if kind == "week":
        return days_text(core.summaries(c, s, t - timedelta(days=6), t), "📅 <b>7 дней</b>", per_heater=False)
    first = t.replace(day=1)
    items = core.summaries(c, s, first, t)
    lines = [f"📅 <b>{MONTHS[t.month].capitalize()} {t.year}</b> ({first.strftime('%d.%m')}–{t.strftime('%d.%m')})"]
    per: dict[str, list[float]] = {}
    for x in items:
        v = per.setdefault(x.heater, [0.0, 0.0])
        v[0] += x.kwh
        v[1] += x.cost_eur
    for h, (kwh, eur) in sorted(per.items(), key=lambda kv: -kv[1][0]):
        lines.append(f"{h}: {num(kwh, ' кВт·ч')} · {num(eur, ' €', 2)}")
    days = len({x.day for x in items}) or 1
    total_kwh = sum(v[0] for v in per.values())
    lines.append(f"<b>Итого:</b> {num(total_kwh, ' кВт·ч')} · {num(sum(v[1] for v in per.values()), ' €', 2)} "
                 f"(в среднем {num(total_kwh / days, ' кВт·ч/день')})")
    return "\n".join(lines) + "\n\n" + forecast_text(c, s)


def now_text(c: Config, s: Store) -> str:
    devices = heater_devices(c, s)
    powers = {d: (w, at) for d, w, at in s.powers()}
    last = s.get("last_ingest")
    lines = ["⚡ <b>Сейчас</b>"]
    total = 0
    for device_id, heater in sorted(devices.items(), key=lambda kv: kv[1]):
        w, at = powers.get(device_id, (None, None))
        state = "—" if w is None else ("🔥 греет" if w > 50 else "· не греет")
        total += w or 0
        lines.append(f"{heater}: <b>{num(w, ' Вт', 0)}</b> {state}")
    lines.append(f"\nВсего: {num(total, ' Вт', 0)}")
    if last:
        age = datetime.now(timezone.utc) - parse_utc(last)
        when = parse_utc(last).astimezone(c.timezone).strftime("%H:%M")
        lines.append(f"Данные с ПК от {when}" + (" ⚠️ ПК давно не присылал данные" if age > timedelta(hours=1) else ""))
    else:
        lines.append("ПК ещё не присылал данные.")
    t = core.today(c)
    items = core.summaries(c, s, t, t)
    lines.append(f"Сегодня: {num(sum(x.kwh for x in items), ' кВт·ч')} · {num(sum(x.cost_eur for x in items), ' €', 2)}")
    return "\n".join(lines)


def forecast_text(c: Config, s: Store) -> str:
    f = core.month_forecast(c, s)
    t = core.today(c)
    lines = [
        f"🔮 <b>Прогноз на {MONTHS[t.month]}</b>",
        f"Уже: {num(f.month_kwh, ' кВт·ч')} · {num(f.month_eur, ' €', 2)}",
        f"К концу месяца: ~{num(f.forecast_kwh, ' кВт·ч', 0)} · ~{num(f.forecast_eur, ' €', 0)} (батареи)",
    ]
    if f.base_eur:
        lines.append(f"+ Grundpreis {num(f.base_eur, ' €', 2)} → ~{num(f.forecast_eur + f.base_eur, ' €', 0)}")
    lines.append(f"Осталось дней: {f.days_left}. Учитывается прогноз погоды на 16 дней.")
    return "\n".join(lines)


def neighbor_text(c: Config, s: Store) -> str:
    shared = [h.name for h in c.heaters if h.shared_with]
    if not shared:
        return "Батарей соседа в config.json не отмечено."
    t = core.today(c)
    this_first = t.replace(day=1)
    prev_last = this_first - timedelta(days=1)
    prev_first = prev_last.replace(day=1)
    lines = ["👥 <b>Доля соседа</b>"]
    for title, a, b in [(MONTHS[t.month].capitalize(), this_first, t),
                        (MONTHS[prev_last.month].capitalize(), prev_first, prev_last)]:
        items = core.summaries(c, s, a, b)
        if not items:
            continue
        all_kwh = sum(x.kwh for x in items)
        mine = [x for x in items if x.heater in shared]
        kwh = sum(x.kwh for x in mine)
        eur = sum(x.cost_eur for x in mine)
        share = kwh / all_kwh * 100 if all_kwh else 0
        lines.append(f"\n<b>{title}</b> ({a.strftime('%d.%m')}–{b.strftime('%d.%m')}):")
        lines.append(f"{', '.join(shared)}: {num(kwh, ' кВт·ч')} · <b>{num(eur, ' €', 2)}</b> · {share:.0f}% расхода батарей")
    return "\n".join(lines)


def meter_text(c: Config, s: Store) -> str:
    if not c.notion_meter_ds:
        return "База «Счётчик» не настроена."
    rows = core.notion(c).query(c.notion_meter_ds, sorts=[{"property": N.P_METER_DATE, "direction": "ascending"}])
    readings = [(N.read_date(r, N.P_METER_DATE), N.read_number(r, N.P_METER_VALUE)) for r in rows]
    readings = [(d, v) for d, v in readings if d and v is not None]
    lines = ["🧮 <b>Счётчик</b>"]
    if not readings:
        lines.append("Показаний пока нет. Нажмите «Ввести показание» и пришлите число с Stromzähler.")
        return "\n".join(lines)
    for d, v in readings[-3:]:
        lines.append(f"{d.strftime('%d.%m.%Y')}: {num(v, ' кВт·ч', 1)}")
    if len(readings) >= 2:
        (d0, v0), (d1, v1) = readings[-2], readings[-1]
        total = v1 - v0
        heat = core.summaries(c, s, d0.date(), d1.date())
        heat_kwh = sum(x.kwh for x in heat)
        tariff = core.tariffs(c).on(d1.date())
        days = max(1, (d1.date() - d0.date()).days)
        lines.append(f"\nЗа {days} дн.: всего <b>{num(total, ' кВт·ч')}</b>, из них батареи {num(heat_kwh, ' кВт·ч')}"
                     + (f" (<b>{heat_kwh / total * 100:.0f}%</b>)" if total > 0 else ""))
        lines.append(f"Остальное (свет, техника, вода): {num(total - heat_kwh, ' кВт·ч')}")
        cost = total * tariff.price + tariff.base_month * days / 30.4
        lines.append(f"Примерно к оплате за период: {num(cost, ' €', 2)}")
    else:
        lines.append("\nПосле второго показания покажу, сколько из общего расхода приходится на батареи.")
    return "\n".join(lines)


def tariff_text(c: Config) -> str:
    t = core.tariffs(c)
    today = datetime.now(c.timezone).date()
    cur = t.on(today)
    lines = ["💶 <b>Тариф</b>", f"Сейчас: <b>{num(cur.price, ' €/кВт·ч', 4)}</b>, Grundpreis {num(cur.base_month, ' €/мес', 2)}"]
    if t.items:
        lines.append("\nИстория:")
        for x in t.items[-5:]:
            lines.append(f"с {x.since.strftime('%d.%m.%Y')}: {num(x.price, ' €/кВт·ч', 4)}, {num(x.base_month, ' €/мес', 2)}")
    lines.append("\nПри смене цены все суммы пересчитываются с выбранной даты (в боте сразу, в Notion — в течение 10 минут).")
    return "\n".join(lines)


def settings_text(c: Config) -> str:
    cur = core.current_settings(c)
    lines = ["🔥 <b>Текущие настройки</b>"]
    for h in c.heaters:
        set_c, mode, since = cur.get(h.name, (None, None, None))
        since_s = f" с {since.astimezone(c.timezone).strftime('%d.%m %H:%M')}" if since else ""
        lines.append(f"{h.name}: <b>{core.setting_label(set_c, mode)}</b>{since_s}")
    return "\n".join(lines)


def status_text(c: Config, s: Store) -> str:
    enabled = core.autocollect_enabled(c)
    last = s.get("last_ingest")
    last_s = parse_utc(last).astimezone(c.timezone).strftime("%d.%m %H:%M") if last else "ещё не было"
    return (f"⚙️ <b>Автосбор: {'включён ▶️' if enabled else 'выключен ⏸'}</b>\n"
            f"Последние данные с ПК: {last_s}\n"
            "Пока сбор выключен, розетки сами хранят почасовую историю ~7 дней — "
            "если включить в этот срок, пропусков не будет.")


def morning_text(c: Config, s: Store) -> str:
    y = core.today(c) - timedelta(days=1)
    text = days_text(core.summaries(c, s, y, y), "☀️ <b>Сводка за вчера</b>")
    text += "\n\n" + forecast_text(c, s)
    found = core.anomalies(c, s, y)
    if found:
        text += "\n\n⚠️ <b>Необычный расход</b>\n" + "\n".join(found)
    return text


def weekly_text(c: Config, s: Store) -> str:
    t = core.today(c)
    this = core.summaries(c, s, t - timedelta(days=6), t)
    prev = core.summaries(c, s, t - timedelta(days=13), t - timedelta(days=7))

    def tot(items, attr):
        return sum(getattr(x, attr) or 0 for x in items)

    lines = ["🗓 <b>Неделя</b>",
             f"Эта неделя: {num(tot(this, 'kwh'), ' кВт·ч')} · {num(tot(this, 'cost_eur'), ' €', 2)}",
             f"Прошлая: {num(tot(prev, 'kwh'), ' кВт·ч')} · {num(tot(prev, 'cost_eur'), ' €', 2)}"]
    def hdd(items):  # every heater row of a day carries the same degree-day value
        return sum({x.day: x.hdd or 0 for x in items}.values())

    hdd_this, hdd_prev = hdd(this), hdd(prev)
    if hdd_this and hdd_prev and tot(prev, "kwh"):
        norm = (tot(this, "kwh") / hdd_this) / (tot(prev, "kwh") / hdd_prev) - 1
        lines.append(f"С поправкой на погоду: {'+' if norm > 0 else ''}{norm * 100:.0f}% к прошлой неделе")
    per = {}
    for x in this:
        per[x.heater] = per.get(x.heater, 0) + x.cost_eur
    if per:
        top = max(per, key=per.get)
        lines.append(f"Самая дорогая батарея: <b>{top}</b> — {num(per[top], ' €', 2)}")
    return "\n".join(lines)
