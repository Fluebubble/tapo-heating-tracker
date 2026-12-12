"""PNG charts for the Telegram bot (matplotlib, no display needed)."""

from __future__ import annotations

import io
from datetime import date, datetime, timedelta

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

from tracker.config import Config  # noqa: E402
from tracker.daily import DaySummary, SettingEntry, day_bounds  # noqa: E402
from tracker.db import Store  # noqa: E402
from tracker.sync import heater_devices  # noqa: E402

COLORS = {"Спальня": "#3b82f6", "Алик": "#a855f7", "Кухня": "#f97316", "Туалет": "#22c55e"}
MODE_COLORS = {"Eco": "#dcfce7", "Comfort": "#ffedd5", "AUTO": "#dbeafe", "Frost": "#f1f5f9", "Off": "#e5e7eb"}
MODE_MARKERS = {"Eco": "o", "Comfort": "s", "AUTO": "^", "Frost": "v", "Off": "x", None: "."}
TEMP_COLOR = "#0f172a"

plt.rcParams.update({
    "font.family": "DejaVu Sans",
    "font.size": 10,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "axes.grid": True,
    "grid.alpha": 0.25,
    "figure.dpi": 130,
})


def _png(fig) -> bytes:
    buf = io.BytesIO()
    fig.tight_layout()
    fig.savefig(buf, format="png")
    plt.close(fig)
    return buf.getvalue()


def _color(heater: str) -> str:
    return COLORS.get(heater, "#64748b")


def day_hourly(c: Config, s: Store, day: date, settings: list[SettingEntry], heater: str | None = None) -> bytes:
    """Hourly kWh per heater (stacked) with the outdoor temperature; for one heater also the
    set temperature / mode as background bands."""
    tz = c.timezone
    start, end = day_bounds(day, tz)
    hours = [start + timedelta(hours=i) for i in range(int((end - start).total_seconds() // 3600))]
    x = [h.astimezone(tz) for h in hours]
    devices = {d: h for d, h in heater_devices(c, s).items() if heater is None or h == heater}

    fig, ax = plt.subplots(figsize=(10, 5))
    bottom = np.zeros(len(hours))
    for device_id, name in sorted(devices.items(), key=lambda kv: kv[1]):
        rows = dict(s.energy_between(device_id, start, end))
        vals = np.array([rows.get(h, 0) / 1000 for h in hours])
        ax.bar(x, vals, width=1 / 24 * 0.85, bottom=bottom, color=_color(name), label=name, align="edge")
        bottom += vals

    if heater:  # background bands for the setting in force
        entries = sorted((e for e in settings if e.heater == heater), key=lambda e: e.when)
        set_c = mode = None
        for e in entries:
            if e.when < start.astimezone(tz):
                set_c = e.set_c if e.set_c is not None else set_c
                mode = e.mode or mode
        cuts = [(start.astimezone(tz), set_c, mode)]
        for e in entries:
            if start.astimezone(tz) <= e.when < end.astimezone(tz):
                set_c = e.set_c if e.set_c is not None else set_c
                mode = e.mode or mode
                cuts.append((e.when, set_c, mode))
        for i, (t0, sc, md) in enumerate(cuts):
            t1 = cuts[i + 1][0] if i + 1 < len(cuts) else end.astimezone(tz)
            if sc is None and md is None:
                continue
            ax.axvspan(t0, t1, color=MODE_COLORS.get(md, "#f8fafc"), alpha=0.6, zorder=0)
            label = " ".join(p for p in [f"{sc:g}°" if sc is not None else "", md or ""] if p)
            ax.text(t0 + (t1 - t0) / 2, 0.97, label, transform=ax.get_xaxis_transform(),
                    ha="center", va="top", fontsize=9, color="#334155")

    ax.set_ylabel("кВт·ч за час")
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%H", tz=tz))
    ax.xaxis.set_major_locator(mdates.HourLocator(interval=2, tz=tz))
    ax.set_xlim(x[0], x[-1] + timedelta(hours=1))

    weather = s.weather_between(start, end)
    if weather:
        ax2 = ax.twinx()
        ax2.plot([t.astimezone(tz) + timedelta(minutes=30) for t, _ in weather], [v for _, v in weather],
                 color=TEMP_COLOR, lw=2, label="улица °C")
        ax2.set_ylabel("улица, °C")
        ax2.grid(False)
        ax2.spines["right"].set_visible(True)
    total = bottom.sum()
    title = f"{heater or 'Все батареи'} · {day.strftime('%d.%m.%Y')} · {total:.1f} кВт·ч"
    ax.set_title(title, loc="left", fontsize=12, fontweight="bold")
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.08), fontsize=8, ncols=5, frameon=False)
    return _png(fig)


def days_bars(items: list[DaySummary], title: str) -> bytes:
    """Daily kWh per heater (stacked), cost on top, outdoor temperature line."""
    days = sorted({x.day for x in items})
    heaters = sorted({x.heater for x in items})
    fig, ax = plt.subplots(figsize=(10, 5))
    bottom = np.zeros(len(days))
    for h in heaters:
        vals = np.array([sum(x.kwh for x in items if x.day == d and x.heater == h) for d in days])
        ax.bar(days, vals, bottom=bottom, color=_color(h), label=h, width=0.8)
        bottom += vals
    for d, top in zip(days, bottom):
        eur = sum(x.cost_eur for x in items if x.day == d)
        ax.text(d, top, f"{eur:.2f}€", ha="center", va="bottom", fontsize=7, color="#334155")
    ax.set_ylabel("кВт·ч за сутки")
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%d.%m"))
    temps = [(d, next((x.out_avg for x in items if x.day == d and x.out_avg is not None), None)) for d in days]
    temps = [(d, t) for d, t in temps if t is not None]
    if temps:
        ax2 = ax.twinx()
        ax2.plot([d for d, _ in temps], [t for _, t in temps], color=TEMP_COLOR, lw=2, marker="o", ms=3)
        ax2.set_ylabel("улица Ø, °C")
        ax2.grid(False)
        ax2.spines["right"].set_visible(True)
    ax.set_ylim(0, (bottom.max() if len(bottom) else 1) * 1.12)
    ax.set_title(f"{title} · {bottom.sum():.0f} кВт·ч · {sum(x.cost_eur for x in items):.2f} €",
                 loc="left", fontsize=12, fontweight="bold")
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.12), fontsize=8, ncols=5, frameon=False)
    fig.autofmt_xdate()
    return _png(fig)


def scatter_weather(items: list[DaySummary]) -> bytes:
    """Daily kWh vs average outdoor temperature, per heater, marker by mode, with a trend line."""
    fig, ax = plt.subplots(figsize=(9, 5.5))
    lines = []
    for h in sorted({x.heater for x in items}):
        pts = [x for x in items if x.heater == h and x.out_avg is not None and x.hours_with_data >= 20]
        if not pts:
            continue
        for mode in {p.mode for p in pts}:
            sub = [p for p in pts if p.mode == mode]
            ax.scatter([p.out_avg for p in sub], [p.kwh for p in sub], color=_color(h),
                       marker=MODE_MARKERS.get(mode, "o"), s=36, alpha=0.85)
        if len(pts) >= 4 and len({p.out_avg for p in pts}) > 1:
            k, b = np.polyfit([p.out_avg for p in pts], [p.kwh for p in pts], 1)
            xs = np.linspace(min(p.out_avg for p in pts), max(p.out_avg for p in pts), 10)
            ax.plot(xs, k * xs + b, color=_color(h), lw=1.5)
            lines.append(f"{h}: {-k:+.2f} кВт·ч в сутки на каждый градус холоднее")
        ax.scatter([], [], color=_color(h), label=h)
    for mode, m in MODE_MARKERS.items():
        if mode and any(x.mode == mode for x in items):
            ax.scatter([], [], color="#64748b", marker=m, label=mode)
    ax.set_xlabel("средняя температура на улице, °C")
    ax.set_ylabel("кВт·ч за сутки")
    ax.set_title("Расход и погода", loc="left", fontsize=12, fontweight="bold")
    ax.legend(fontsize=8, frameon=False, ncols=2)
    if lines:
        fig.text(0.01, 0.01, "\n".join(lines), fontsize=8, color="#334155", va="bottom")
        fig.subplots_adjust(bottom=0.12 + 0.03 * len(lines))
    buf = io.BytesIO()
    fig.savefig(buf, format="png", bbox_inches="tight")
    plt.close(fig)
    return buf.getvalue()


def before_after(heater: str, items: list[DaySummary], change: datetime, label_before: str,
                 label_after: str) -> tuple[bytes, str]:
    """Weather-normalised consumption (kWh per degree day) before and after a setting change."""
    change_day = change.date()
    before = [x for x in items if x.heater == heater and x.day < change_day and x.kwh_per_hdd]
    after = [x for x in items if x.heater == heater and x.day > change_day and x.kwh_per_hdd]
    b = sum(x.kwh for x in before) / max(1e-9, sum(x.hdd for x in before)) if before else None
    a = sum(x.kwh for x in after) / max(1e-9, sum(x.hdd for x in after)) if after else None
    fig, ax = plt.subplots(figsize=(7, 4.5))
    vals = [b or 0, a or 0]
    bars = ax.bar([f"до\n{label_before}", f"после\n{label_after}"], vals, color=["#94a3b8", _color(heater)], width=0.5)
    for bar, v, n in zip(bars, vals, [len(before), len(after)]):
        ax.text(bar.get_x() + bar.get_width() / 2, v, f"{v:.2f}\n({n} дн.)", ha="center", va="bottom", fontsize=9)
    ax.set_ylabel("кВт·ч на градусо-день")
    ax.set_title(f"{heater}: до и после {change.strftime('%d.%m %H:%M')}", loc="left", fontsize=12, fontweight="bold")
    if a is not None and b:
        diff = (a - b) / b * 100
        verdict = f"С поправкой на погоду расход {'вырос' if diff > 0 else 'снизился'} на {abs(diff):.0f}%."
    else:
        verdict = "Пока мало данных для сравнения (нужны хотя бы 1–2 полных дня до и после)."
    return _png(fig), verdict
