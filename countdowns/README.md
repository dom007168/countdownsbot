# Telegram Group Countdown Bot & Live Web Dashboard

A Telegram countdown bot with a **real-time 1-second web dashboard** (FastAPI + dark navy/cyan UI), persistent SQLite storage, smart milestone notifications, and `Asia/Phnom_Penh` timezone support.

## Features

- **Real-Time Web Dashboard (`http://localhost:8000`)**: Updates every 1 second using `target_ms - Date.now()` (drift-free, survives page refresh & server restart).
- **Telegram Bot Commands**:
  - `/add YYYY-MM-DD [HH:MM] [emoji] <title>` — Add a new countdown (prevents duplicates)
  - `/list` or `/countdown` — View all countdowns with progress bar & inline **Open Live 1s Countdown** button
  - `/edit <id> YYYY-MM-DD [HH:MM] [emoji] <title>` — Edit an existing countdown
  - `/delete <id>` (or `/remove <id>`) — Delete a countdown
  - `/live [id]` & `/stoplive` — Update a Telegram message every 1 minute (respecting API rate limits)
  - `/help` — Show all commands
- **Smart Notifications**:
  - Daily reminder at `DAILY_REMINDER_TIME` (default `19:00` in `Asia/Phnom_Penh`)
  - One-time milestone alerts at **7 days**, **1 day**, **1 hour**, **1 minute**, and **event start (0s)**

## Setup & Run

1. **Install dependencies**:
   ```cmd
   python -m venv .venv
   .venv\Scripts\python.exe -m pip install -r requirements.txt
   ```
2. **Configure `.env`**:
   ```cmd
   copy .env.example .env
   notepad .env
   ```
   Set `TELEGRAM_BOT_TOKEN`, `TIMEZONE=Asia/Phnom_Penh`, `DAILY_REMINDER_TIME=19:00`, and `WEB_APP_URL`.
3. **Start the bot + web dashboard**:
   ```cmd
   .venv\Scripts\python.exe bot.py
   ```
   Open `http://localhost:8000` in your browser to view the live dashboard.

## Running Tests

```cmd
.venv\Scripts\python.exe -m pytest -v
```
