# Tapo Heating Tracker

Tracks how much electricity each electric heater uses, using Tapo P115 smart plugs, and relates it to the outdoor temperature, the heater's set temperature and the room temperature.

## How it works

- **Tapo P110/P115 plugs** keep their own history: hourly values for the last ~7 days, daily for ~3 months, monthly for 12 months. There is no official cloud API, so the data is read **locally** from the home network.
- Because the plug stores the history, the collector does **not** have to run 24/7. It runs on a home PC whenever the PC is on and catches up on everything since the last run. Running at least once every 6 days means no data is lost.
- Outdoor temperature comes from [Open-Meteo](https://open-meteo.com/) (free, no API key).
- Results go to a **Notion** dashboard; a **Telegram bot** (GitHub Actions) sends daily summaries and accepts manual input (set temperature, mode, room temperature).

## Roadmap

1. [x] Connection check: find the plugs and show what data they provide
2. [ ] Collector: hourly energy + outdoor temperature into SQLite
3. [ ] Notion sync and dashboard
4. [ ] Telegram bot (daily summary, manual input)
5. [ ] Analytics: kWh per heating degree day, month-end cost forecast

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

## Troubleshooting

- **Authentication error**: check the e-mail/password in `.env`. Since some firmware versions, Tapo devices also require "Third-Party Compatibility" to be enabled in the Tapo app (Me → Third-Party Services).
- **Timeouts**: the plug may be on a guest Wi-Fi or a different network than the PC.

## Security

- Credentials and tokens live only in `.env` (local) and GitHub Secrets (for the bot).
- Local data (`data/`, SQLite files) is git-ignored.

## License

MIT
