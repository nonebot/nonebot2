"""Treat QQ pokes as lightweight conversation events."""

import asyncio
from collections.abc import Callable
from random import random
from time import time
from typing import TYPE_CHECKING

from nonebot import logger, on_command, on_message, on_notice, require
from nonebot.adapters.onebot.v11 import (
    Bot,
    GroupMessageEvent,
    PokeNotifyEvent,
    PrivateMessageEvent,
)
from nonebot.adapters.onebot.v11.exception import OneBotV11AdapterException

from .memory import format_history, format_user_message
from .minimax import reasoning_options
from .personality import load_personality
from .prompts import build_system_prompt

if TYPE_CHECKING:
    from openai import AsyncOpenAI

    from .config import Config

storage = require("db_storage")
_COOLDOWN_SECONDS = 10
_API_TIMEOUT_SECONDS = 5
_REPLY_CHANCE = 0.7
_REPLY_TIMEOUT_SECONDS = 6
_BUSY_WINDOW_SECONDS = 30
_BUSY_INCOMING_MESSAGES = 4
_FALLBACK_REPLY = "在呢，咋啦"
_recent_pokes: set[tuple[int, int | None, int]] = set()


def _poke_notice_to_me(event: PokeNotifyEvent) -> bool:
    return event.is_tome()


def _private_poke_message(event: PrivateMessageEvent) -> bool:
    return bool(
        event.sub_type == "friend" and event.message and event.message[0].type == "poke"
    )


def _has_active_group_chat(rows: list[dict], self_id: str, now: float) -> bool:
    recent = [row for row in rows if now - _BUSY_WINDOW_SECONDS <= row["time"] <= now]
    incoming = sum(row["direction"] == "incoming" for row in recent)
    return incoming >= _BUSY_INCOMING_MESSAGES and any(
        row["direction"] == "outgoing" and str(row["user_id"]) == self_id
        for row in recent
    )


class PokeChat:
    def __init__(
        self,
        settings: "Config",
        client: "AsyncOpenAI | None",
        group_busy: Callable[[int, int], bool],
    ) -> None:
        self.settings = settings
        self.client = client
        self.group_busy = group_busy

    async def _draft(self, event: PokeNotifyEvent | PrivateMessageEvent) -> str | None:
        group_id = getattr(event, "group_id", None) or None
        self_id = str(event.self_id)
        rows = await storage.api.get_recent_messages(
            self_id=self_id,
            message_type="group" if group_id is not None else "private",
            target_id=str(group_id if group_id is not None else event.user_id),
            current_message_id=getattr(event, "message_id", None),
            limit=12,
        )
        now = time()
        if group_id is not None and _has_active_group_chat(rows, self_id, now):
            return None
        if self.client is None:
            return _FALLBACK_REPLY

        history = format_history(
            rows[-self.settings.chat_history_limit :],
            self_id=self_id,
            max_chars=min(self.settings.chat_history_max_chars, 3500),
        )
        personality = await load_personality(event.self_id)
        prompt = build_system_prompt(now, style_hints=personality.hints())
        prompt += (
            "\n刚才有人通过 QQ 戳了你一下，没有附带文字。"
            "像平时聊天一样用一句短话接住，可以顺着同一会话的近期话题。"
            "也可能只是顺手互动，话题不明确时就轻松打个招呼。"
            "回复只写要发出去的文字。"
        )
        poke = format_user_message(str(event.user_id), {}, "[戳了你一下]", event.time)
        model = self.client.with_options(max_retries=0)
        response = await model.chat.completions.create(
            model=self.settings.chat_model,
            messages=[
                {"role": "system", "content": prompt},
                *history,
                {"role": "user", "content": poke},
            ],
            max_tokens=96,
            extra_body=reasoning_options(self.settings.chat_model),
        )
        text = response.choices[0].message.content if response.choices else None
        return (text or "").strip() or _FALLBACK_REPLY

    async def respond(
        self,
        bot: Bot,
        event: PokeNotifyEvent | PrivateMessageEvent,
    ) -> None:
        if event.user_id <= 0 or event.user_id == event.self_id:
            return
        group_id = getattr(event, "group_id", None) or None
        if group_id is not None and self.group_busy(event.self_id, group_id):
            return
        if random() >= _REPLY_CHANCE:
            return

        try:
            text = await asyncio.wait_for(self._draft(event), _REPLY_TIMEOUT_SECONDS)
        except Exception as exc:  # noqa: BLE001 - A poke can use a short local reply.
            logger.warning("戳一戳聊天生成失败 ({})", type(exc).__name__)
            text = _FALLBACK_REPLY
        if text and (group_id is None or not self.group_busy(event.self_id, group_id)):
            await bot.send(event, text, at_sender=group_id is not None)


async def _poke_sender(
    bot: Bot,
    event: PokeNotifyEvent | GroupMessageEvent | PrivateMessageEvent,
) -> None:
    user_id = event.user_id
    if user_id <= 0 or user_id == event.self_id:
        return
    group_id = getattr(event, "group_id", None) or None
    key = (event.self_id, group_id, user_id)
    if key in _recent_pokes:
        return

    _recent_pokes.add(key)
    asyncio.get_running_loop().call_later(_COOLDOWN_SECONDS, _recent_pokes.discard, key)
    params = {"user_id": user_id}
    if group_id is not None:
        params["group_id"] = group_id
    try:
        await bot.call_api("send_poke", _timeout=_API_TIMEOUT_SECONDS, **params)
    except OneBotV11AdapterException as exc:
        logger.warning("NapCat 戳一戳发送失败 ({})", type(exc).__name__)
        await bot.send(event, "在呢，刚才戳不回去", at_sender=group_id is not None)


async def handle_poke_command(
    bot: Bot,
    event: GroupMessageEvent | PrivateMessageEvent,
) -> None:
    if isinstance(event, GroupMessageEvent) and event.anonymous is not None:
        return
    if isinstance(event, PrivateMessageEvent) and event.sub_type != "friend":
        return
    await _poke_sender(bot, event)


def install_poke_handlers(
    settings: "Config",
    client: "AsyncOpenAI | None",
    group_busy: Callable[[int, int], bool],
) -> None:
    chat = PokeChat(settings, client, group_busy)
    # 状态插件在优先级 10 接收这两种事件，命中后即使沉默也拦截该插件。
    on_notice(rule=_poke_notice_to_me, priority=6, block=True, handlers=[chat.respond])
    on_message(
        rule=_private_poke_message,
        priority=6,
        block=True,
        handlers=[chat.respond],
    )
    on_command(
        "戳我",
        aliases={"戳一戳"},
        priority=8,
        block=True,
        handlers=[handle_poke_command],
    )
