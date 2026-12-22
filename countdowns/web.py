import os
from datetime import datetime
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo

from fastapi import FastAPI, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from storage import (
    DEFAULT_TIMEZONE,
    compute_progress,
    get_all_countdowns,
    get_countdowns,
    init_db,
)

STATIC_DIR = Path(__file__).parent / "static"

app = FastAPI(title="Countdown Bot Dashboard", docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


def _get_tz() -> ZoneInfo:
    return ZoneInfo(os.getenv("TIMEZONE", DEFAULT_TIMEZONE))


@app.on_event("startup")
def on_startup() -> None:
    init_db()


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok", "timezone": os.getenv("TIMEZONE", DEFAULT_TIMEZONE)}


@app.get("/api/countdowns")
def list_countdowns(chat_id: Optional[int] = Query(default=None)) -> dict:
    tz = _get_tz()
    now = datetime.now(tz)
    reminder_time = os.getenv("DAILY_REMINDER_TIME", "19:00")

    items = get_countdowns(chat_id) if chat_id is not None else get_all_countdowns()
    result = []
    for cd in items:
        target_dt = datetime.fromisoformat(cd.target_iso)
        if target_dt.tzinfo is None:
            target_dt = target_dt.replace(tzinfo=tz)
        target_ms = int(target_dt.timestamp() * 1000)
        remaining_sec = max(0, int((target_dt - now).total_seconds()))
        progress = round(compute_progress(cd.created_iso, cd.target_iso, now), 2)

        if remaining_sec == 0:
            status = "expired"
        elif remaining_sec <= 3600:
            status = "soon"
        else:
            status = "active"

        result.append(
            {
                "id": cd.id,
                "chat_id": cd.chat_id,
                "title": cd.title,
                "emoji": cd.emoji,
                "target_iso": target_dt.isoformat(),
                "target_ms": target_ms,
                "target_display": target_dt.strftime("%b %d, %Y • %I:%M %p"),
                "progress": progress,
                "status": status,
                "next_reminder": reminder_time,
            }
        )

    return {
        "timezone": os.getenv("TIMEZONE", DEFAULT_TIMEZONE),
        "server_now_ms": int(now.timestamp() * 1000),
        "countdowns": result,
    }
