"""Conversation-scoped memory and raw message search tools."""

import asyncio
import json

from nonebot import logger, require
from nonebot.adapters.onebot.v11 import (
    GroupMessageEvent,
    MessageEvent,
    PrivateMessageEvent,
)
from openai.types.chat import ChatCompletionToolUnionParam

from .long_term import db, private_scope

storage = require("db_storage")

TOOLS: list[ChatCompletionToolUnionParam] = [
    {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string", "description": "回忆主题或查询关键词"}},
                "required": ["query"],
                "additionalProperties": False,
            },
        },
    }
    for name, description in (
        ("search_memory", "回忆当前私聊用户长期的称呼、偏好或约定。群聊或没有长期记忆时查原始聊天。"),
        ("search_chat_history", "需要核对原话、具体聊天内容或历史细节时，查当前会话的原始聊天。"),
    )
]


async def _search_chat_messages(query: str, event: MessageEvent) -> str:
    if isinstance(event, PrivateMessageEvent):
        scope = await private_scope(event.self_id, event.user_id)
    elif isinstance(event, GroupMessageEvent):
        conversation_id = await storage.conversations.get_or_create_conversation(
            self_id=str(event.self_id), message_type="group", group_id=str(event.group_id),
        )
        scope = storage.api.ConversationScope(
            self_id=str(event.self_id), conversation_id=conversation_id, message_type="group",
        )
    else:
        raise ValueError("This event is not a chat message")
    hits = await storage.api.search_chat_messages(scope=scope, query=query)
    return json.dumps({"messages": hits}, ensure_ascii=False)


async def search_chat_messages(query: str, event: MessageEvent) -> str:
    if not isinstance(event, PrivateMessageEvent):
        return await _search_chat_messages(query, event)
    try:
        return await asyncio.wait_for(_search_chat_messages(query, event), timeout=3)
    except Exception as exc:
        logger.warning("私聊历史检索未完成 ({})", type(exc).__name__)
        return json.dumps({"messages": [], "status": "unavailable"})


async def search_memory(query: str, event: MessageEvent) -> str:
    if isinstance(event, PrivateMessageEvent):
        recent = []
        try:
            loop = asyncio.get_running_loop()
            deadline = loop.time() + 2
            scope = await asyncio.wait_for(private_scope(event.self_id, event.user_id), timeout=2)
            recent = await asyncio.wait_for(
                db.list_memories(scope, str(event.user_id), limit=6),
                timeout=deadline - loop.time(),
            )
            if len(recent) > 5:
                hits = await asyncio.wait_for(
                    storage.api.search_memories(scope, query, top_k=5),
                    timeout=deadline - loop.time(),
                )
                if hits:
                    return json.dumps(
                        {"memories": [{"id": hit.memory_id, "content": hit.content} for hit in hits]},
                        ensure_ascii=False,
                    )
        except Exception as exc:
            logger.warning("长期记忆检索未完成，继续使用已有上下文 ({})", type(exc).__name__)
        if recent:
            return json.dumps({"memories": recent[:5]}, ensure_ascii=False)
    return await search_chat_messages(query, event)
