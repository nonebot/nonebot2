import asyncio
import json
from dataclasses import dataclass
from typing import cast
from weakref import WeakValueDictionary

from nonebot import get_plugin_config, logger, on_message
from nonebot.adapters.onebot.v11 import (
    Bot,
    GroupMessageEvent,
    MessageEvent,
    MessageSegment,
    PrivateMessageEvent,
)
from nonebot.compat import model_dump
from openai import AsyncOpenAI
from openai.types.chat import ChatCompletionMessageParam

from .config import Config
from .daily_life import install_life_schedule
from .long_term import queue_private_messages
from .memory import format_user_message, load_history
from .persona_memory import PERSONA_TOOL_NAMES, PERSONA_TOOLS, use_persona_memory
from .persona_memory import config as persona_config
from .prompts import build_system_prompt
from .tools import TOOLS, search_memory

config = get_plugin_config(Config)
client = AsyncOpenAI(api_key=config.chat_api_key, base_url=config.chat_base_url)
install_life_schedule(client, config.chat_model)
# 同一群／私聊串行回答，成功发送及保存后，下个问题才能继续读取历史。
_conversation_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
_QUIET_WINDOW = 0.8
_MAX_GROUP_BATCH_WAIT = 10.0


def _should_answer(event: MessageEvent) -> bool:
    if isinstance(event, PrivateMessageEvent):
        return True
    if isinstance(event, GroupMessageEvent):
        self_id = str(event.self_id)
        # 适配器可能从处理后的消息移除了 @，原始消息会保留该消息段。
        return any(
            segment.type == "at" and str(segment.data.get("qq")) == self_id
            for segment in event.original_message
        )
    return False


chat = on_message(rule=_should_answer, priority=99, block=True)


@dataclass
class _PendingMessages:
    events: list[MessageEvent]
    last_message_at: float


_pending_messages: dict[tuple[str, str], _PendingMessages] = {}


async def _collect_messages(
    key: tuple[str, str], event: MessageEvent,
) -> list[MessageEvent] | None:
    loop = asyncio.get_running_loop()
    now = loop.time()
    pending = _pending_messages.get(key)
    if pending is not None:
        pending.events.append(event)
        pending.last_message_at = now
        return None

    pending = _PendingMessages([event], now)
    _pending_messages[key] = pending
    max_deadline = (
        now + _MAX_GROUP_BATCH_WAIT
        if isinstance(event, GroupMessageEvent)
        else float("inf")
    )
    try:
        while True:
            deadline = min(pending.last_message_at + _QUIET_WINDOW, max_deadline)
            delay = deadline - loop.time()
            if delay <= 0:
                return pending.events
            await asyncio.sleep(delay)
    finally:
        _pending_messages.pop(key)


async def _answer(
    messages: list[ChatCompletionMessageParam], event: MessageEvent,
) -> str | None:
    persona_enabled = bool(persona_config.muse_api_token)
    tools = TOOLS + PERSONA_TOOLS if persona_enabled else TOOLS
    tool_choice = "auto"
    for turn in range(3):
        response = await client.chat.completions.create(
            model=config.chat_model, messages=messages, tools=tools, tool_choice=tool_choice,
        )
        reply = response.choices[0].message
        if not reply.tool_calls or tool_choice == "none":
            return reply.content
        messages.append(cast("ChatCompletionMessageParam", reply.model_dump(exclude_none=True)))
        called = set()
        for index, call in enumerate(reply.tool_calls):
            if call.type != "function":
                raise ValueError("模型请求了未知工具")
            name = call.function.name
            arguments = json.loads(call.function.arguments)
            if not isinstance(arguments, dict):
                raise ValueError("工具参数格式错误")
            logger.info("模型请求调用工具：{}", name)
            if name == "search_memory":
                query = arguments.get("query")
                if not isinstance(query, str) or not query.strip():
                    raise ValueError("查询词必须是非空字符串")
                result = await search_memory(query=query.strip(), event=event)
                results = json.loads(result)
                logger.info(
                    "检索返回 {} 条记忆、{} 条原始消息",
                    len(results.get("memories", [])), len(results.get("messages", [])),
                )
            elif persona_enabled and name in PERSONA_TOOL_NAMES:
                result = await use_persona_memory(name, arguments, event, f"{turn}:{index}")
            else:
                raise ValueError("模型请求了未知工具")
            called.add(name)
            messages.append({"role": "tool", "tool_call_id": call.id, "content": result})
        # 角色经历可先查再追加，普通聊天检索仍用一次工具回合。
        follow_up = (
            turn == 0 and "recall_life" in called and "remember_life" not in called
        )
        tool_choice = "auto" if follow_up else "none"
    return None


@chat.handle()
async def handle_chat(bot: Bot, event: MessageEvent):
    if str(event.user_id) == str(event.self_id):
        return

    group = isinstance(event, GroupMessageEvent)
    target_id = event.group_id if group else event.user_id
    key = f"{event.self_id}:{event.message_type}:{target_id}"

    sender_key = str(event.user_id)
    if group and event.anonymous is not None:
        sender_key = f"anonymous:{event.anonymous.id}"
    batch = await _collect_messages((key, sender_key), event)
    if batch is None:
        return

    latest = batch[-1]
    if isinstance(latest, PrivateMessageEvent):
        queue_private_messages([item for item in batch if isinstance(item, PrivateMessageEvent)])
    lock = _conversation_locks.setdefault(key, asyncio.Lock())

    async with lock:
        try:
            history = await load_history(
                latest, config.chat_history_limit, config.chat_history_max_chars,
                batch_message_ids={item.message_id for item in batch},
            )
            user_text = "\n".join(
                format_user_message(
                    str(item.user_id), model_dump(item.sender), item.get_plaintext(),
                    item.time,
                    model_dump(item.anonymous)
                    if isinstance(item, GroupMessageEvent) and item.anonymous
                    else None,
                )
                for item in batch
            )
            messages: list[ChatCompletionMessageParam] = [
                {"role": "system", "content": build_system_prompt(
                    latest.time, life_memory=bool(persona_config.muse_api_token),
                )},
                *history,
                {"role": "user", "content": user_text},
            ]
            text = await _answer(messages, latest)
            if not text or not text.strip():
                raise ValueError("模型没有返回文字。")
        except Exception:
            logger.exception("聊天或记忆检索失败")
            text = "聊天暂时出了点问题，等会儿再试试。"
        if isinstance(latest, GroupMessageEvent):
            # 合批的 matcher 仍绑定首条事件，引用时使用最后一条触发消息。
            await bot.send(latest, MessageSegment.text(text), reply_message=True)
        else:
            await chat.send(text)
    await chat.finish()
