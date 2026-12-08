"""将近期收发记录整理成上下文；优先使用 Redis，缺失时回查 MySQL。"""

import json
from collections.abc import Collection
from typing import Literal

from nonebot import require
from nonebot.adapters.onebot.v11 import GroupMessageEvent, MessageEvent
from openai.types.chat import ChatCompletionMessageParam

from .prompts import format_message_time
from .stickers import cached_sticker_description, media_hint

storage = require("db_storage")


def format_user_message(user_id, sender, content: str, timestamp: int, anonymous=None) -> str:
    if isinstance(sender, str):
        sender = json.loads(sender)
    sender = sender or {}
    if anonymous:
        if isinstance(anonymous, str):
            anonymous = json.loads(anonymous)
        label = f"匿名成员 {anonymous.get('name', '')}"
    else:
        name = sender.get("card") or sender.get("nickname") or "用户"
        label = f"{name}（QQ：{user_id}）"
    timestamp_text = format_message_time(timestamp)
    return f"[{timestamp_text}] {label}：{content}"


async def load_history(
    event: MessageEvent, limit: int, max_chars: int,
    *, batch_message_ids: Collection[int] = (),
) -> list[ChatCompletionMessageParam]:
    group = isinstance(event, GroupMessageEvent)
    return await load_conversation_history(
        self_id=str(event.self_id),
        message_type="group" if group else "private",
        target_id=str(event.group_id if group else event.user_id),
        current_message_id=event.message_id,
        limit=limit,
        max_chars=max_chars,
        batch_message_ids=batch_message_ids,
    )


async def load_conversation_history(
    *,
    self_id: str,
    message_type: Literal["group", "private"],
    target_id: str,
    limit: int,
    max_chars: int,
    current_message_id: int | None = None,
    batch_message_ids: Collection[int] = (),
) -> list[ChatCompletionMessageParam]:
    rows = await storage.api.get_recent_messages(
        self_id=self_id, message_type=message_type, target_id=target_id,
        current_message_id=current_message_id, limit=limit,
    )
    return format_history(
        rows, self_id=self_id, max_chars=max_chars, batch_message_ids=batch_message_ids,
    )


def format_history(
    rows: list[dict], *, self_id: str, max_chars: int,
    batch_message_ids: Collection[int] = (),
) -> list[ChatCompletionMessageParam]:
    # 保留最近内容，限制模型输入体积；完整原文仍然保留在数据库。
    history: list[ChatCompletionMessageParam] = []
    remaining = max_chars
    for row in reversed(rows):
        if row.get("message_id") in batch_message_ids:
            continue
        content = row["text_content"] or ""
        segments = row["message"]
        if isinstance(segments, str):
            segments = json.loads(segments)
        hints = "".join(
            media_hint(segment["type"], segment.get("data") or {})
            for segment in segments
        )
        for segment in segments:
            if segment["type"] in {"image", "mface"} and (
                description := cached_sticker_description(
                    self_id, segment.get("data") or {},
                )
            ):
                hints += f" [图片识别：{description}]"
        if hints:
            content = f"{content} {hints}".strip()
        elif not content:
            content = " ".join(f"[{seg['type']}]" for seg in segments if seg["type"] != "text")
        if not content:
            continue
        outgoing = row["direction"] == "outgoing" and str(row["user_id"]) == self_id
        if not outgoing:
            content = format_user_message(
                row["user_id"], row["sender"], content, row["time"], row.get("anonymous"),
            )
        if remaining <= 0:
            break
        if len(content) > remaining:
            # 只截取发给模型的副本。
            marker = "…[上下文截断]"
            if remaining <= len(marker):
                break
            content = content[:remaining - len(marker)] + marker
        if outgoing:
            history.append({"role": "assistant", "content": content})
        else:
            history.append({"role": "user", "content": content})
        remaining -= len(content)
    history.reverse()
    return history
