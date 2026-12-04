# Tapo Heating Tracker

Tracks how much electricity each electric heater uses, using Tapo P115 smart plugs, and relates it to the outdoor temperature, the heater's set temperature and the room temperature.

## How it works

- **Tapo P110/P115 plugs** keep their own history: hourly values for the last ~7 days, daily for ~3 months, monthly for 12 months. There is no official cloud API, so the data is read **locally** from the home network.
- Because the plug stores the history, the collector does **not** have to run 24/7. It runs on a home PC whenever the PC is on and catches up on everything since the last run. Running at least once every 6 days means no data is lost.
- Outdoor temperature comes from [Open-Meteo](https://open-meteo.com/) (free, no API key).
- Results go to a **Notion** dashboard; a **Telegram bot** (GitHub Actions) sends daily summaries and accepts manual input (set temperature, mode, room temperature).

## Architecture

```
 Tapo P115 plugs ──LAN──► collector (Windows PC, hourly) ──► SQLite (data/tracker.db)
 Open-Meteo ────────────►        │
                                 ▼
                        Notion: "Дни" (daily rows + charts), "Журнал настроек", "Управление"
                                 ▲
 Telegram ◄──► bot (GitHub Actions, every ~5-15 min) — on/off switch, reports, manual input
```

- `tracker/collect.py` — reads the plugs (hourly Wh for the last 7 days), outdoor temperature, stores everything in SQLite and writes one row per heater per day to Notion: kWh, cost, outdoor avg/min/max, heating degree days, kWh per degree day, set temperature/mode and room temperature from the settings log.
- **On/off switch**: the checkbox *Автосбор включён* in the Notion database *Управление*. The collector checks it on every run; the bot toggles it with `/on` and `/off`. While it is off, the plugs keep ~7 days of hourly history, so nothing is lost if it is switched back on in time.
- `tracker/bot.py` — stateless Telegram bot run by `.github/workflows/telegram-bot.yml`.
- Non-secret settings (heaters, location, tariff, Notion IDs) live in `config.json`.

## Roadmap

1. [x] Connection check: find the plugs and show what data they provide
2. [x] Collector: hourly energy + outdoor temperature into SQLite
3. [x] Notion sync and dashboard, on/off switch
4. [x] Telegram bot (daily summary, manual input, on/off)
5. [ ] Month-end cost forecast, tariff with base price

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

### Telegram bot (GitHub Actions)

1. Create a bot with [@BotFather](https://t.me/BotFather) and copy its token.
2. In the GitHub repository: *Settings → Secrets and variables → Actions → New repository secret*:
   - `TELEGRAM_BOT_TOKEN` — the bot token
   - `NOTION_TOKEN` — the same Notion token as in `.env`
   - `TELEGRAM_ALLOWED_CHAT_IDS` — your chat id (write anything to the bot; it answers with your id). Several ids: comma-separated.
3. *Actions* tab → enable workflows if asked. The bot answers within ~5-15 minutes (GitHub schedules are best-effort) and sends a summary every morning.

Commands: `/today`, `/week`, `/status`, `/on`, `/off`, `кухня 18 eco` (set temperature/mode), `комната спальня 19.5` (room temperature).

Note: GitHub disables scheduled workflows in a repository with no commits for 60 days; re-enable it in the *Actions* tab if that happens.

## Troubleshooting

- **Authentication error**: check the e-mail/password in `.env`. Since some firmware versions, Tapo devices also require "Third-Party Compatibility" to be enabled in the Tapo app (Me → Third-Party Services).
- **Timeouts**: the plug may be on a guest Wi-Fi or a different network than the PC.

## Security

- Credentials and tokens live only in `.env` (local) and GitHub Secrets (for the bot).
- Local data (`data/`, SQLite files) is git-ignored.

## License

MIT
