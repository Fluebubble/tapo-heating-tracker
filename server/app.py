"""Web app (Passenger WSGI on the shared hosting): Telegram webhook + ingest API for the PC collector."""

from __future__ import annotations

import hmac
import os
import logging
import threading
from logging.handlers import RotatingFileHandler

from flask import Flask, abort, jsonify, request

from tracker.config import DATA_DIR
from tracker.net import prefer_ipv4

from . import core
from .bot import Bot

DATA_DIR.mkdir(parents=True, exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    handlers=[RotatingFileHandler(DATA_DIR / "app.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")],
)
log = logging.getLogger("server.app")
prefer_ipv4()
app = Flask(__name__)
_lock = threading.Lock()  # SQLite + Notion writes: one update at a time


def _check_bearer() -> None:
    c = core.cfg()
    token = request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
    if not c.ingest_token or not hmac.compare_digest(token, c.ingest_token):
        abort(401)


@app.get("/")
def index():
    return "tapo-heating-tracker: ok"


@app.get("/api/config")
def api_config():
    _check_bearer()
    c = core.cfg()
    try:
        enabled = core.autocollect_enabled(c)
    except Exception:
        log.exception("reading the on/off switch failed")
        enabled = True
    return jsonify({"enabled": enabled})


@app.post("/api/ingest")
def api_ingest():
    _check_bearer()
    payload = request.get_json(force=True, silent=False)
    with _lock:
        res = core.ingest(core.cfg(), payload)
    log.info("ingest: %s", res)
    return jsonify(res)


@app.get("/api/widget")
def api_widget():
    """Aggregate numbers for the iPhone widget. Public by design: no names of people, no settings."""
    c = core.cfg()
    with _lock:
        data = core.cached("widget", 120, lambda: core.widget_data(c))
    return jsonify(data)


@app.get("/api/report")
def api_report():
    """Read-only data for the Google Sheets report (Apps Script pulls it hourly)."""
    c = core.cfg()
    token = request.args.get("token", "")
    expected = os.getenv("REPORT_TOKEN", "")
    if not expected or not hmac.compare_digest(token, expected):
        abort(401)
    with _lock:
        data = core.report_data(c)
    return jsonify(data)


@app.post("/tg/<secret>")
def telegram_webhook(secret: str):
    c = core.cfg()
    header = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
    if not c.webhook_secret or not hmac.compare_digest(secret, c.webhook_secret) \
            or not hmac.compare_digest(header, c.webhook_secret):
        abort(404)
    update = request.get_json(force=True, silent=True) or {}
    try:
        with _lock:
            Bot(c).handle(update)
    except Exception:
        log.exception("update failed: %s", str(update)[:300])
        try:
            chat = (update.get("message") or update.get("callback_query", {}).get("message") or {}).get("chat", {}).get("id")
            if chat:
                Bot(c).tg.send(chat, "⚠️ Что-то пошло не так, попробуйте ещё раз. Ошибка записана в лог.")
        except Exception:
            pass
    return "ok"  # always 200, otherwise Telegram keeps re-sending the update
