# Tapo Heating Tracker

Tracks how much electricity each electric heater uses, using Tapo P115 smart plugs, and relates it to the outdoor temperature, the heater's set temperature and the room temperature.

## How it works

- **Tapo P110/P115 plugs** keep their own history: hourly values for the last ~7 days, daily for ~3 months, monthly for 12 months. There is no official cloud API, so the data is read **locally** from the home network.
- Because the plug stores the history, the collector does **not** have to run 24/7. It runs on a home PC whenever the PC is on and catches up on everything since the last run. Running at least once every 6 days means no data is lost.
- Outdoor temperature comes from [Open-Meteo](https://open-meteo.com/) (free, no API key).
- Results go to a **Notion** dashboard; a **Telegram bot** (GitHub Actions) sends daily summaries and accepts manual input (set temperature, mode, room temperature).

## Architecture

```
 Tapo P115 plugs ──LAN──► collector (Windows PC, every 15 min) ──HTTPS──► server (shared hosting, Flask/Passenger)
                                                                            │  SQLite: hourly energy, weather, state
 Open-Meteo (weather, forecast) ───────────────────────────────────────────►│
                                                                            ├─► Notion: daily rows, settings log, tariffs, meter
 Telegram ◄──── webhook (instant answers, buttons, charts) ─────────────────┘
```

- **PC collector** (`tracker/collect.py`): reads hourly Wh (last 7 days) and the current power of every plug and posts them to `/api/ingest`. Without a server it falls back to writing to Notion itself.
- **Server** (`server/`): Flask app run by Passenger (cPanel "Setup Python App").
  - `app.py` — Telegram webhook and the ingest API (bearer token).
  - `bot.py` — menu keyboard and inline buttons: heater settings (heater → °C → mode), room temperature, charts, current power, summaries, month forecast, tariff with recalculation, meter readings, neighbour's share, auto-collect on/off.
  - `charts.py` — matplotlib PNGs: hourly per day (with set temperature/mode bands), daily bars, consumption vs. outdoor temperature with trend lines, before/after a setting change.
  - `tasks.py` — cron every 10 min: weather, Notion sync, alerts (full power for hours, plug or PC silent), morning summary, frost warning, weekly summary.
- **Notion** stays the place to read and edit: *Дни* (daily rows + charts), *Журнал настроек* (a setting holds until the next entry; edits recompute all affected days), *Тарифы* (price valid from a date), *Счётчик*, *Управление* (auto-collect switch).

## Server deployment (cPanel)

1. Clone the repo into the home directory and create a Python app (Python 3.11+), application root = the clone, startup file `passenger_wsgi.py`, entry point `application`, URL = the (sub)domain.
2. Install `requirements-server.txt` into the app's virtualenv.
3. Create `.env` in the clone: `NOTION_TOKEN`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_ALLOWED_CHAT_IDS`, `INGEST_TOKEN`, `WEBHOOK_SECRET`, `TRACKER_DATA_DIR` (outside the web root).
4. Cron: `*/10 * * * * cd ~/tapo-heating-tracker && $PY -m server.tasks tick` and `*/5 * * * * PY=$PY bash ~/tapo-heating-tracker/scripts/deploy.sh` (auto-deploy from GitHub).
5. `python -m server.tasks setup` registers the webhook and the command list.

## Roadmap

1. [x] Connection check
2. [x] Collector, SQLite, weather
3. [x] Notion sync, dashboard, on/off switch
4. [x] Telegram bot v2 on the server: buttons, charts, tariff, meter, forecast, alerts
5. [ ] Google Sheets monthly report with charts

## Setup (Windows 11)

### Quick way

1. Clone the repository (or download `windows/bootstrap.ps1`, which installs Git if needed and clones it).
2. Double-click **`setup.bat`**. It installs Python 3.12 if missing (via `winget`), creates `.venv`, installs the dependencies, creates `.env` from `.env.example` and opens it in Notepad.
3. Fill in `TAPO_USERNAME` and `TAPO_PASSWORD` (the e-mail and password of your Tapo app account), save and close Notepad. The `.env` file is git-ignored and never leaves your PC.
4. Double-click **`check.bat`**. The output is also saved to `data/check_log.txt`.

### Manual way (PowerShell)

```powershell
git clone https://github.com/Fluebubble/tapo-heating-tracker.git
cd tapo-heating-tracker
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
notepad .env
python scripts\check_plugs.py
```

### What the check shows

The PC must be on the same Wi-Fi/LAN as the plugs. Expected output: every plug with its name, IP, current power, today's and this month's energy, and kWh per day for the last week.

If no plugs are found, look up each plug's IP in the Tapo app (plug → ⚙ → Device info) and put them into `TAPO_PLUG_IPS` in `.env`. It also helps to give the plugs a fixed IP in the router (FRITZ!Box: Home Network → Network → device → "Always assign this IPv4 address").

### Hourly collection (Task Scheduler)

1. Create a Notion integration at <https://www.notion.so/profile/integrations> (type *Internal*), copy its token into `NOTION_TOKEN` in `.env`.
2. Open the dashboard page in Notion → `•••` → *Connections* → add the integration.
3. Double-click **`install_task.bat`**. It registers the task *TapoHeatingTracker* (every hour + after logon) and runs it once. Log: `data/collect.log`.
4. `collect_now.bat` runs the collector by hand and prints the log (ignores the on/off switch).

## Troubleshooting

- **Authentication error**: check the e-mail/password in `.env`. Since some firmware versions, Tapo devices also require "Third-Party Compatibility" to be enabled in the Tapo app (Me → Third-Party Services).
- **Timeouts**: the plug may be on a guest Wi-Fi or a different network than the PC.

## Security

- Credentials and tokens live only in `.env` (local) and GitHub Secrets (for the bot).
- Local data (`data/`, SQLite files) is git-ignored.

## License

MIT
