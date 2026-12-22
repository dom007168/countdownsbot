import asyncio
import html
import logging
import os
import threading
import time as pytime
from datetime import datetime, time
from zoneinfo import ZoneInfo

import uvicorn
from dotenv import load_dotenv
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import BadRequest, RetryAfter, TelegramError
from telegram.ext import Application, CommandHandler, ContextTypes

from storage import (
    DEFAULT_TIMEZONE,
    add_countdown,
    compute_progress,
    get_all_chat_ids,
    get_all_countdowns,
    get_countdowns,
    get_remaining_parts,
    init_db,
    mark_notified,
    parse_target_datetime,
    remove_countdown,
    update_countdown,
)

load_dotenv()

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

TIMEZONE_NAME = os.getenv("TIMEZONE", DEFAULT_TIMEZONE)
TZ = ZoneInfo(TIMEZONE_NAME)
DAILY_REMINDER_STR = os.getenv("DAILY_REMINDER_TIME", "07:00")
WEB_APP_URL = os.getenv("WEB_APP_URL", "").rstrip("/")

# Active 1-second live tasks keyed by (chat_id, countdown_id)
LIVE_TASKS: dict[tuple[int, int], asyncio.Task] = {}


def _parse_reminder_time(value: str) -> time:
    try:
        hour_s, min_s = value.split(":", 1)
        return time(hour=int(hour_s), minute=int(min_s), second=0, tzinfo=TZ)
    except Exception:
        return time(hour=7, minute=0, second=0, tzinfo=TZ)


def _live_keyboard(chat_id: int) -> InlineKeyboardMarkup | None:
    if not WEB_APP_URL:
        return None
    url = f"{WEB_APP_URL}/?chat_id={chat_id}"
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton("🌐 Open Live 1s Web Dashboard", url=url)]]
    )


def format_countdown_card(
    cd_id: int,
    title: str,
    target_iso: str,
    now: datetime,
    emoji: str = "🏖️",
    created_iso: str = "",
    is_live: bool = False,
) -> str | None:
    """Format a single countdown in the professional box layout, or None if expired."""
    parts = get_remaining_parts(target_iso, now)
    if parts is None:
        return None

    days, hours, minutes, seconds = parts
    safe_title = html.escape(title.upper())
    target_dt = datetime.fromisoformat(target_iso)
    if target_dt.tzinfo is None:
        target_dt = target_dt.replace(tzinfo=TZ)
    else:
        target_dt = target_dt.astimezone(TZ)

    date_str = target_dt.strftime("%B %d, %Y")
    time_str = target_dt.strftime("%I:%M %p")
    progress = compute_progress(created_iso, target_iso, now)

    grid = (
        f"{days:>4}          {hours:02d}\n"
        f"DAYS         HOURS\n\n"
        f" {minutes:02d}           {seconds:02d}\n"
        f"MINUTES     SECONDS"
    )
    live_line = "\n🔄 Live Update: Every second" if is_live else f"\n⏰ Daily Reminder: {DAILY_REMINDER_STR} (Cambodia Time, UTC+7)"
    return (
        f"{html.escape(emoji)} <b>{safe_title} COUNTDOWN</b> (#{cd_id})\n"
        f"<pre>{grid}</pre>\n"
        f"📊 Progress: {progress:.1f}%\n"
        f"📅 Target: {date_str}\n"
        f"🕒 Time: {time_str}\n"
        f"🌏 Timezone: {TIMEZONE_NAME} (Cambodia Time, UTC+7)\n"
        f"🟢 Status: COUNTING DOWN"
        f"{live_line}"
    )


def build_countdown_message(chat_id: int) -> str | None:
    """Build a box-style HTML countdown message for a chat, or None if no countdowns."""
    countdowns = get_countdowns(chat_id)
    if not countdowns:
        return None

    now = datetime.now(TZ)
    blocks = []

    for cd in countdowns:
        card = format_countdown_card(
            cd.id, cd.title, cd.target_iso, now, cd.emoji, cd.created_iso
        )
        if card is None:
            safe_title = html.escape(cd.title.upper())
            blocks.append(f"🎉 <b>{safe_title}</b> (#{cd.id})\n🔴 Status: EVENT STARTED (100.0%)")
        else:
            blocks.append(card)

    return "\n\n━━━━━━━━━━━━━━━\n\n".join(blocks) if blocks else None


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Send welcome and usage instructions."""
    help_text = (
        "👋 <b>Countdown Bot</b>\n\n"
        f"All times use <b>{TIMEZONE_NAME}</b> (Cambodia Time, UTC+7).\n"
        f"Daily reminder: <b>{DAILY_REMINDER_STR}</b> (Cambodia Time, UTC+7).\n\n"
        "<b>Commands:</b>\n"
        "• <code>/add YYYY-MM-DD HH:MM [emoji] &lt;title&gt;</code> — Add countdown (Cambodia Time)\n"
        "  Example: <code>/add 2026-12-26 23:30 🏖️ Trip Siemreap</code>\n"
        "• <code>/list</code> or <code>/countdown</code> — Show all countdowns\n"
        "• <code>/edit &lt;id&gt; YYYY-MM-DD [HH:MM] [emoji] &lt;title&gt;</code> — Edit countdown\n"
        "• <code>/delete &lt;id&gt;</code> — Delete countdown\n"
        "• <code>/live &lt;id&gt;</code> — Start 1-second live countdown\n"
        "• <code>/live status</code> — Show active live countdowns\n"
        "• <code>/stoplive</code> or <code>/stoplive &lt;id&gt;</code> — Stop live updates\n"
        "• <code>/help</code> — Show this message"
    )
    await update.message.reply_text(
        help_text,
        parse_mode="HTML",
        reply_markup=_live_keyboard(update.effective_chat.id),
    )


async def add_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Add a new countdown for the current chat using Cambodia local time."""
    if not context.args:
        await update.message.reply_text(
            "Usage: <code>/add YYYY-MM-DD [HH:MM] [emoji] &lt;title&gt;</code>\n"
            "Example (Cambodia Time, UTC+7): <code>/add 2026-12-26 23:30 🏖️ Trip Siemreap</code>",
            parse_mode="HTML",
        )
        return

    try:
        target_dt, title, emoji = parse_target_datetime(context.args, TZ)
    except ValueError as exc:
        await update.message.reply_text(f"❌ {html.escape(str(exc))}", parse_mode="HTML")
        return

    now = datetime.now(TZ)
    if target_dt <= now:
        await update.message.reply_text("❌ Target date/time must be in the future (Cambodia Time, UTC+7).")
        return

    chat_id = update.effective_chat.id
    try:
        cd_id = add_countdown(chat_id, title, target_dt, emoji=emoji, created_dt=now)
    except ValueError as exc:
        await update.message.reply_text(f"⚠️ {html.escape(str(exc))}", parse_mode="HTML")
        return

    card = format_countdown_card(
        cd_id, title, target_dt.isoformat(), now, emoji, now.isoformat()
    )
    await update.message.reply_text(
        card, parse_mode="HTML", reply_markup=_live_keyboard(chat_id)
    )


async def edit_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Edit an existing countdown: /edit <id> YYYY-MM-DD [HH:MM] [emoji] <title>."""
    if not context.args or not context.args[0].isdigit() or len(context.args) < 3:
        await update.message.reply_text(
            "Usage: <code>/edit &lt;id&gt; YYYY-MM-DD [HH:MM] [emoji] &lt;title&gt;</code>",
            parse_mode="HTML",
        )
        return

    cd_id = int(context.args[0])
    try:
        target_dt, title, emoji = parse_target_datetime(context.args[1:], TZ)
    except ValueError as exc:
        await update.message.reply_text(f"❌ {html.escape(str(exc))}", parse_mode="HTML")
        return

    now = datetime.now(TZ)
    if target_dt <= now:
        await update.message.reply_text("❌ Target date/time must be in the future (Cambodia Time, UTC+7).")
        return

    chat_id = update.effective_chat.id
    if not update_countdown(chat_id, cd_id, title=title, target_dt=target_dt, emoji=emoji):
        await update.message.reply_text(f"❌ Countdown #{cd_id} not found in this chat.")
        return

    card = format_countdown_card(
        cd_id, title, target_dt.isoformat(), now, emoji, now.isoformat()
    )
    await update.message.reply_text(
        f"✏️ Updated!\n\n{card}",
        parse_mode="HTML",
        reply_markup=_live_keyboard(chat_id),
    )


async def list_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """List all countdowns in the current chat."""
    chat_id = update.effective_chat.id
    msg = build_countdown_message(chat_id)
    if not msg:
        await update.message.reply_text(
            "No countdowns in this chat. Use <code>/add YYYY-MM-DD HH:MM &lt;title&gt;</code> to create one!",
            parse_mode="HTML",
        )
        return
    await update.message.reply_text(
        msg, parse_mode="HTML", reply_markup=_live_keyboard(chat_id)
    )


def _cancel_live_task(chat_id: int, cd_id: int) -> bool:
    task = LIVE_TASKS.pop((chat_id, cd_id), None)
    if task and not task.done():
        task.cancel()
        return True
    return False


async def remove_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Delete a countdown by ID and stop its live task if running."""
    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text("Usage: <code>/delete &lt;id&gt;</code>", parse_mode="HTML")
        return

    cd_id = int(context.args[0])
    chat_id = update.effective_chat.id
    _cancel_live_task(chat_id, cd_id)
    if remove_countdown(chat_id, cd_id):
        await update.message.reply_text(f"🗑️ Deleted countdown #{cd_id}.")
    else:
        await update.message.reply_text(f"❌ Countdown #{cd_id} not found in this chat.")


async def _run_live_countdown(
    bot,
    chat_id: int,
    message_id: int,
    cd_id: int,
    title: str,
    target_iso: str,
    emoji: str,
    created_iso: str,
) -> None:
    """Drift-free 1-second live countdown loop using editMessageText."""
    consecutive_errors = 0
    try:
        while True:
            # Sleep until the next whole second to prevent drift
            now_mono = pytime.monotonic()
            await asyncio.sleep(1.0 - (now_mono % 1.0))

            now = datetime.now(TZ)
            card = format_countdown_card(
                cd_id, title, target_iso, now, emoji, created_iso, is_live=True
            )
            if card is None:
                safe_title = html.escape(title.upper())
                try:
                    await bot.edit_message_text(
                        chat_id=chat_id,
                        message_id=message_id,
                        text=f"🎉 <b>{safe_title}</b> (#{cd_id})\n🔴 Status: EVENT STARTED (100.0%)",
                        parse_mode="HTML",
                    )
                except TelegramError:
                    pass
                break

            try:
                await bot.edit_message_text(
                    chat_id=chat_id,
                    message_id=message_id,
                    text=card,
                    parse_mode="HTML",
                    reply_markup=_live_keyboard(chat_id),
                )
                consecutive_errors = 0
            except RetryAfter as exc:
                wait_s = float(exc.retry_after) + 0.5
                logger.warning(
                    "HTTP 429 rate limit on live #%s (chat %s); sleeping %.1fs",
                    cd_id,
                    chat_id,
                    wait_s,
                )
                await asyncio.sleep(wait_s)
            except BadRequest as exc:
                if "message is not modified" in str(exc).lower():
                    continue
                logger.warning("Stopping live #%s due to BadRequest: %s", cd_id, exc)
                break
            except TelegramError as exc:
                consecutive_errors += 1
                logger.warning("Live #%s edit failed (%d/5): %s", cd_id, consecutive_errors, exc)
                if consecutive_errors >= 5:
                    logger.error("Stopping live #%s after 5 consecutive errors.", cd_id)
                    break
                await asyncio.sleep(2.0)
    except asyncio.CancelledError:
        logger.info("Live countdown #%s in chat %s cancelled.", cd_id, chat_id)
    finally:
        LIVE_TASKS.pop((chat_id, cd_id), None)


async def live_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Start a 1-second live countdown or check /live status."""
    chat_id = update.effective_chat.id

    if context.args and context.args[0].lower() == "status":
        active = [cd_id for (c_id, cd_id), t in LIVE_TASKS.items() if c_id == chat_id and not t.done()]
        if not active:
            await update.message.reply_text("ℹ️ No live countdowns are currently running in this chat.")
        else:
            ids_str = ", ".join(f"#{i}" for i in sorted(active))
            await update.message.reply_text(f"🔄 Active live countdowns: {ids_str}")
        return

    countdowns = get_countdowns(chat_id)
    if not countdowns:
        await update.message.reply_text("No active countdowns in this chat.")
        return

    target_cd = countdowns[0]
    if context.args and context.args[0].isdigit():
        wanted_id = int(context.args[0])
        matched = [c for c in countdowns if c.id == wanted_id]
        if not matched:
            await update.message.reply_text(f"❌ Countdown #{wanted_id} not found.")
            return
        target_cd = matched[0]

    now = datetime.now(TZ)
    card = format_countdown_card(
        target_cd.id,
        target_cd.title,
        target_cd.target_iso,
        now,
        target_cd.emoji,
        target_cd.created_iso,
        is_live=True,
    )
    if card is None:
        await update.message.reply_text("🎉 That countdown has already started!")
        return

    _cancel_live_task(chat_id, target_cd.id)
    sent = await update.message.reply_text(
        card, parse_mode="HTML", reply_markup=_live_keyboard(chat_id)
    )
    task = asyncio.create_task(
        _run_live_countdown(
            context.bot,
            chat_id,
            sent.message_id,
            target_cd.id,
            target_cd.title,
            target_cd.target_iso,
            target_cd.emoji,
            target_cd.created_iso,
        )
    )
    LIVE_TASKS[(chat_id, target_cd.id)] = task


async def stoplive_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Stop all live countdowns or a specific /stoplive <id> in this chat."""
    chat_id = update.effective_chat.id
    if context.args and context.args[0].isdigit():
        cd_id = int(context.args[0])
        if _cancel_live_task(chat_id, cd_id):
            await update.message.reply_text(f"⏹️ Stopped live countdown #{cd_id}.")
        else:
            await update.message.reply_text(f"ℹ️ Live countdown #{cd_id} is not running.")
        return

    stopped = 0
    for (c_id, cd_id) in list(LIVE_TASKS.keys()):
        if c_id == chat_id and _cancel_live_task(c_id, cd_id):
            stopped += 1

    if stopped:
        await update.message.reply_text(f"⏹️ Stopped {stopped} live countdown(s).")
    else:
        await update.message.reply_text("ℹ️ No live countdowns are currently running.")


async def daily_countdown_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Send daily countdown updates to all chats with active countdowns."""
    for chat_id in get_all_chat_ids():
        msg = build_countdown_message(chat_id)
        if not msg:
            continue
        try:
            await context.bot.send_message(
                chat_id=chat_id,
                text=msg,
                parse_mode="HTML",
                reply_markup=_live_keyboard(chat_id),
            )
        except Exception as exc:
            logger.warning("Failed to send daily countdown to %s: %s", chat_id, exc)


async def milestone_check_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Check and send 7d, 1d, 1h, 1m, and event-start notifications once."""
    now = datetime.now(TZ)
    for cd in get_all_countdowns():
        target_dt = datetime.fromisoformat(cd.target_iso)
        if target_dt.tzinfo is None:
            target_dt = target_dt.replace(tzinfo=TZ)
        else:
            target_dt = target_dt.astimezone(TZ)
        rem = (target_dt - now).total_seconds()
        safe_title = html.escape(cd.title)

        milestone = None
        text = None
        if rem <= 0 and not cd.notified_0:
            milestone = "notified_0"
            text = f"🎉 <b>{cd.emoji} {safe_title}</b> has started! (Cambodia Time, UTC+7)"
        elif 0 < rem <= 60 and not cd.notified_1m:
            milestone = "notified_1m"
            text = f"🚨 <b>{cd.emoji} {safe_title}</b> starts in <b>1 minute</b>!"
        elif 60 < rem <= 3600 and not cd.notified_1h:
            milestone = "notified_1h"
            text = f"⏳ <b>{cd.emoji} {safe_title}</b> starts in <b>1 hour</b>!"
        elif 3600 < rem <= 86400 and not cd.notified_1d:
            milestone = "notified_1d"
            text = f"📅 <b>{cd.emoji} {safe_title}</b> is <b>1 day</b> away!"
        elif 86400 < rem <= 7 * 86400 and not cd.notified_7d:
            milestone = "notified_7d"
            text = f"🗓️ <b>{cd.emoji} {safe_title}</b> is <b>7 days</b> away!"

        if milestone and text:
            mark_notified(cd.id, milestone)
            try:
                await context.bot.send_message(
                    chat_id=cd.chat_id,
                    text=text,
                    parse_mode="HTML",
                    reply_markup=_live_keyboard(cd.chat_id),
                )
            except Exception as exc:
                logger.warning("Failed milestone %s for #%s: %s", milestone, cd.id, exc)


async def _on_shutdown(app: Application) -> None:
    """Cancel all active live tasks cleanly on bot shutdown."""
    for key in list(LIVE_TASKS.keys()):
        _cancel_live_task(*key)


def _start_web_server() -> None:
    port = int(os.getenv("PORT", "8000"))
    uvicorn.run("web:app", host="0.0.0.0", port=port, log_level="warning")


def main() -> None:
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not token or token == "your_bot_token_here":
        raise RuntimeError(
            "TELEGRAM_BOT_TOKEN is not set. Copy .env.example to .env and add your token."
        )

    init_db()

    threading.Thread(target=_start_web_server, daemon=True).start()
    logger.info("Web dashboard started on port %s", os.getenv("PORT", "8000"))

    app = Application.builder().token(token).post_shutdown(_on_shutdown).build()
    app.add_handler(CommandHandler(["start", "help"], start_command))
    app.add_handler(CommandHandler(["add", "set"], add_command))
    app.add_handler(CommandHandler("edit", edit_command))
    app.add_handler(CommandHandler(["list", "countdown", "now"], list_command))
    app.add_handler(CommandHandler("live", live_command))
    app.add_handler(CommandHandler("stoplive", stoplive_command))
    app.add_handler(CommandHandler(["delete", "remove"], remove_command))

    app.job_queue.run_daily(
        daily_countdown_job,
        time=_parse_reminder_time(DAILY_REMINDER_STR),
        name="daily_countdown",
    )
    app.job_queue.run_repeating(
        milestone_check_job,
        interval=60,
        first=10,
        name="milestone_check",
    )

    asyncio.set_event_loop(asyncio.new_event_loop())
    logger.info("Bot started. Timezone: %s (Cambodia Time, UTC+7), Daily reminder: %s", TIMEZONE_NAME, DAILY_REMINDER_STR)
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
