"""Offer an available time and contact the same friend after they confirm."""

import asyncio
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from typing import Literal

from nonebot import get_bots, logger, on_message, require
from nonebot.adapters.onebot.v11 import (
    Bot,
    GroupMessageEvent,
    MessageEvent,
    PrivateMessageEvent,
)
from nonebot.adapters.onebot.v11.exception import ActionFailed, NetworkError
from nonebot.matcher import Matcher
from nonebot.message import event_preprocessor
from nonebot.typing import T_State

from .group_reply import mentions_bot
from .life_routine import (
    Activity,
    busy_focus_end,
    busy_reason,
    next_free_time,
    personal_plans,
)
from .persona_memory import BEIJING_TIME, config, is_admin_message, is_admin_private

_DATABASE = (
    Path(__file__).resolve().parents[3] / "data" / "xiaoli-chat-appointments.sqlite3"
)
_CONFIRM = {
    "好",
    "好的",
    "行",
    "可以",
    "就这么定",
    "到时找我",
    "到点找我",
    "好啊",
    "好呀",
}
_CANCEL = {"/取消约聊", "取消约聊", "别来找我了", "今天先不约了"}
_TIME = re.compile(
    r"(?P<day>今天|明天|今晚)?\s*(?P<period>凌晨|早上|上午|中午|下午|晚上)?\s*"
    r"(?P<hour>\d{1,2}|[一二两三四五六七八九十]{1,3})"
    r"(?:(?:[:：](?P<minute>\d{2}))|(?:点(?P<part>半|\d{1,2}分?)?))"
)
_NUMBERS = {char: number for number, char in enumerate("零一二三四五六七八九十")}
_NUMBERS.update({"两": 2, "十一": 11, "十二": 12})
_HOURS_PER_DAY = 24
_MINUTES_PER_HOUR = 60
_HOURS_PER_PERIOD = 12
ADMIN_BUSY_REPLY_KEY = "ai_agent.admin_busy_reply"
URGENT_CALL_KEY = "ai_agent.urgent_call"
FOCUS_WINDOW_KEY = "ai_agent.focus_window"


def _is_urgent_admin_call(event: MessageEvent) -> bool:
    text = event.get_plaintext().strip().rstrip("。！!，,？? ")
    if isinstance(event, PrivateMessageEvent):
        return text in {"快来快来", "/快来"} and is_admin_private(event)
    if not isinstance(event, GroupMessageEvent) or text not in {"快来快来", "快来"}:
        return False
    if not is_admin_message(event):
        return False
    if mentions_bot(event):
        return True
    return text == "快来快来" and not (
        event.reply or any(segment.type == "at" for segment in event.original_message)
    )


@event_preprocessor
async def mark_chat_availability(event: MessageEvent, state: T_State) -> None:
    if _is_urgent_admin_call(event):
        state[URGENT_CALL_KEY] = True
        return
    if not config.muse_auto_life_enabled:
        return
    now = datetime.now(BEIJING_TIME)
    persona = str(event.self_id)
    if busy_focus_end(persona, now):
        state[FOCUS_WINDOW_KEY] = True
        return
    if not is_admin_private(event):
        return
    try:
        plans = await asyncio.to_thread(personal_plans, persona, now)
    except sqlite3.Error as error:
        logger.warning("小黎的个人安排暂时无法读取 ({})", type(error).__name__)
        plans = ()
    if busy_reason(persona, now, plans):
        state[ADMIN_BUSY_REPLY_KEY] = True


def _parse_time(text: str, now: datetime) -> datetime | None:
    match = _TIME.fullmatch(text.strip())
    if match is None:
        return None
    hour_text = match["hour"]
    hour = int(hour_text) if hour_text.isdecimal() else _NUMBERS.get(hour_text, -1)
    part = match["part"]
    minute = int(match["minute"]) if match["minute"] else 0
    if part:
        minute = 30 if part == "半" else int(part.removesuffix("分"))
    if not 0 <= hour < _HOURS_PER_DAY or not 0 <= minute < _MINUTES_PER_HOUR:
        return None
    period = match["period"] or ("晚上" if match["day"] == "今晚" else "")
    if period in {"下午", "晚上"} and 1 <= hour < _HOURS_PER_PERIOD:
        hour += _HOURS_PER_PERIOD
    if not period and not hour_text.isdecimal() and hour < _HOURS_PER_PERIOD:
        return None  # “八点” needs a day period. A 24h clock such as 08:00 is explicit.
    when = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return when + timedelta(days=1) if match["day"] == "明天" else when


def _connect() -> sqlite3.Connection:
    _DATABASE.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(_DATABASE)
    db.execute("""CREATE TABLE IF NOT EXISTS appointments (
        bot INTEGER, person INTEGER, offered_at INTEGER,
        offered_for INTEGER, due INTEGER,
        claimed_at INTEGER, retry_at INTEGER,
        PRIMARY KEY (bot, person)
    )""")
    return db


def _get_appointment(
    bot: int, person: int
) -> tuple[int | None, int | None, int | None]:
    with closing(_connect()) as db:
        return db.execute(
            "SELECT offered_at, offered_for, due FROM appointments "
            "WHERE bot=? AND person=?",
            (bot, person),
        ).fetchone() or (None, None, None)


def scheduled_chat_times(bot: int, now: datetime) -> tuple[datetime, ...]:
    with closing(_connect()) as db:
        return tuple(
            datetime.fromtimestamp(due, BEIJING_TIME)
            for (due,) in db.execute(
                "SELECT due FROM appointments WHERE bot=? AND due > ?",
                (bot, int(now.timestamp())),
            )
        )


def _set_appointment(
    bot: int,
    person: int,
    offered_at: int,
    offered_for: int,
    *,
    status: Literal["offered", "confirmed", "automatic"],
) -> bool:
    # 新提议可以等确认，已有的正式约聊继续有效。自动邀约只填补空位。
    due = offered_for if status != "offered" else None
    with closing(_connect()) as db, db:
        return bool(
            db.execute(
                """INSERT INTO appointments VALUES (?, ?, ?, ?, ?, NULL, NULL)
                ON CONFLICT (bot, person) DO UPDATE SET
                    offered_at=excluded.offered_at, offered_for=excluded.offered_for,
                    claimed_at=CASE WHEN excluded.due IS NULL THEN claimed_at END,
                    retry_at=CASE WHEN excluded.due IS NULL THEN retry_at END,
                    due=COALESCE(excluded.due, due)
                WHERE NOT ? OR appointments.due IS NULL""",
                (bot, person, offered_at, offered_for, due, status == "automatic"),
            ).rowcount
        )


def _cancel(bot: int, person: int, due: int | None = None) -> bool:
    with closing(_connect()) as db, db:
        if due is None:
            return bool(
                db.execute(
                    "DELETE FROM appointments WHERE bot=? AND person=?", (bot, person)
                ).rowcount
            )
        query = "DELETE FROM appointments WHERE bot=? AND person=? AND due=?"
        return bool(db.execute(query, (bot, person, due)).rowcount)


def _due_appointments(bot: int, now: int) -> list[tuple[int, int]]:
    with closing(_connect()) as db, db:
        db.execute(
            "DELETE FROM appointments WHERE bot=? AND due < ?", (bot, now - 30 * 60)
        )
        return db.execute(
            """SELECT person, due FROM appointments WHERE bot=? AND due <= ?
            AND claimed_at IS NULL AND (retry_at IS NULL OR retry_at <= ?)
            ORDER BY due""",
            (bot, now, now),
        ).fetchall()


def _claim_appointment(bot: int, person: int, due: int, now: int) -> bool:
    """发送前占用仍然有效的约聊，避免并发重复发送或送出已改期的邀约。"""
    with closing(_connect()) as db, db:
        return bool(
            db.execute(
                """UPDATE appointments SET claimed_at=?
            WHERE bot=? AND person=? AND due=?
            AND claimed_at IS NULL AND (retry_at IS NULL OR retry_at <= ?)""",
                (now, bot, person, due, now),
            ).rowcount
        )


def _retry_appointment(bot: int, person: int, due: int, now: int) -> None:
    with closing(_connect()) as db, db:
        db.execute(
            """UPDATE appointments SET claimed_at=NULL, retry_at=?
            WHERE bot=? AND person=? AND due=? AND claimed_at=?""",
            (now + 60, bot, person, due, now),
        )


def _time_label(when: datetime, now: datetime) -> str:
    return f"{'明天' if when.date() > now.date() else '今天'}{when:%H:%M}"


async def appointment_reply(
    bot: int,
    person: int,
    text: str,
    now: datetime,
) -> str | None:
    now_stamp = int(now.timestamp())
    text = text.strip().rstrip("。！!，,？?")
    if text in _CANCEL:
        await asyncio.to_thread(_cancel, bot, person)
        return "好，先把约聊取消啦"
    command = re.fullmatch(r"/?约聊(?:\s+(.+))?", text)
    request = re.fullmatch(
        r"(?:那就|那你|那|咱们)?\s*(.+?)\s*(?:你?(?:来)?找我(?:聊天|聊)?|再聊|聊吧|聊)(?:可以吗)?",
        text,
    )
    time_text = command[1] if command else request[1] if request else None
    when = _parse_time(time_text, now) if time_text else None
    if command and when is None:
        return "可以发 /约聊 18:30，或者 /约聊 明天晚上八点"
    if when is None and text in _CONFIRM:
        offered_at, offered_for, due = await asyncio.to_thread(
            _get_appointment,
            bot,
            person,
        )
        if (
            offered_at is not None
            and offered_for is not None
            and offered_for != due
            and now_stamp < offered_for
            and 0 <= now_stamp - offered_at <= 10 * 60
        ):
            when = datetime.fromtimestamp(offered_for, BEIJING_TIME)
    if when is not None:
        plans = await asyncio.to_thread(personal_plans, str(bot), now)
        plans = tuple(Activity("忙自己的事", plan.start, plan.end) for plan in plans)
        return await _confirm_if_free(bot, person, now, when, plans)
    return await _busy_reply(bot, person, now)


async def _confirm_if_free(
    bot: int,
    person: int,
    now: datetime,
    when: datetime,
    plans: tuple[Activity, ...],
) -> str:
    if when <= now:
        return "这个时间已经过了，再约个之后的时间吧"
    reason = busy_reason(str(bot), when, plans)
    available = next_free_time(str(bot), when, plans) if reason else when
    await asyncio.to_thread(
        _set_appointment,
        bot,
        person,
        int(now.timestamp()),
        int(available.timestamp()),
        status="offered" if reason else "confirmed",
    )
    label = _time_label(available, now)
    return (
        f"那会儿我{reason}，{label}可以吗？"
        if reason
        else f"好，约在{label}，到时候我来找你"
    )


async def _busy_reply(bot: int, person: int, now: datetime) -> str | None:
    end = busy_focus_end(str(bot), now)
    if end is None:
        return None
    booked = await asyncio.to_thread(
        _set_appointment,
        bot,
        person,
        int(now.timestamp()),
        int(end.timestamp()),
        status="automatic",
    )
    if not booked:
        return ""  # The same friend already has a scheduled follow-up.
    return f"我手头有件事得忙完，{_time_label(end, now)}我来找你哈"


def _private_friend(event: PrivateMessageEvent) -> bool:
    return (
        isinstance(event, PrivateMessageEvent)
        and event.sub_type == "friend"
        and event.self_id != event.user_id
    )


async def _handle_availability(matcher: Matcher, event: PrivateMessageEvent) -> None:
    try:
        reply = await appointment_reply(
            event.self_id,
            event.user_id,
            event.get_plaintext(),
            datetime.now(BEIJING_TIME),
        )
    except sqlite3.Error as error:
        logger.warning("小黎的约聊暂时不可用 ({})", type(error).__name__)
        return
    if reply is not None:
        matcher.stop_propagation()
        if reply:
            await matcher.finish(reply)


async def _contact_due() -> None:
    now = int(datetime.now(BEIJING_TIME).timestamp())
    for adapter_bot in get_bots().values():
        if not isinstance(adapter_bot, Bot):
            continue
        try:
            bot = int(adapter_bot.self_id)
            due_items = await asyncio.to_thread(_due_appointments, bot, now)
            for person, due in due_items:
                if await asyncio.to_thread(_claim_appointment, bot, person, due, now):
                    await _send_appointment(adapter_bot, bot, person, due, now)
        except sqlite3.Error as error:
            logger.warning("小黎的约聊消息未确认发送 ({})", type(error).__name__)


async def _send_appointment(
    adapter_bot: Bot, bot: int, person: int, due: int, now: int
) -> None:
    try:
        await adapter_bot.send_private_msg(
            user_id=person, message="我来啦，你现在方便聊嘛？"
        )
    except ActionFailed as error:
        await asyncio.to_thread(_retry_appointment, bot, person, due, now)
        logger.warning("小黎的约聊消息发送失败，将重试 ({})", type(error).__name__)
    except NetworkError as error:
        # The adapter may already have sent the message before losing the response.
        logger.warning("小黎的约聊消息发送结果未知 ({})", type(error).__name__)
    else:
        await asyncio.to_thread(_cancel, bot, person, due)


def install_life_appointments() -> None:
    if not config.muse_auto_life_enabled:
        return
    on_message(
        rule=_private_friend,
        priority=90,
        block=False,
        handlers=[_handle_availability],
    )
    require("nonebot_plugin_apscheduler")
    from nonebot_plugin_apscheduler import scheduler

    scheduler.add_job(
        _contact_due,
        "interval",
        seconds=10,
        id="xiaoli-chat-appointments",
        max_instances=1,
    )
