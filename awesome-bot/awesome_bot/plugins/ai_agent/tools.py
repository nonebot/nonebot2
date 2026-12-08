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
from .prompts import format_message_time

storage = require("db_storage")

from ..db_storage.schemas import ConversationScope

_MAX_MEMORY_DISTANCE = 0.65

TOOLS: list[ChatCompletionToolUnionParam] = [
    {
        "type": "function",
        "function": {
            "name": "search_memory",
            "description": (
                "回忆当前会话以前聊过的称呼、偏好、约定或细节。"
                "先查相关长期记忆，找不到时在近期原始聊天中搜索。"
                "query 使用具体主题或关键词。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "回忆主题或查询关键词"}
                },
                "required": ["query"],
                "additionalProperties": False,
            },
        },
    }
]


async def _search_chat_messages(
    scope: ConversationScope, query: str, message_id: int
) -> str:
    hits = await storage.api.search_chat_messages(
        scope=scope,
        query=query,
        exclude_message_id=message_id,
    )
    messages = [{**hit, "sent_at": format_message_time(hit["time"])} for hit in hits]
    return json.dumps({"messages": messages}, ensure_ascii=False)


async def _related_memories(
    scope: ConversationScope, user_id: str, query: str
) -> list[dict]:
    recent = await db.list_memories(scope, user_id, limit=5)
    if not recent:
        return []
    # 新保存的记忆可能还在建索引，精确关键词可以直接匹配 MySQL。
    keyword = query.casefold()
    exact = [
        row
        for row in recent
        if len(keyword) >= 2 and keyword in row["content"].casefold()
    ]
    if exact:
        return exact
    hits = await storage.api.search_memories(scope, query, top_k=5)
    return [
        {"id": hit.memory_id, "content": hit.content}
        for hit in hits
        if hit.distance <= _MAX_MEMORY_DISTANCE
    ]


async def _search_private_memory(query: str, event: PrivateMessageEvent) -> str:
    try:
        scope = await asyncio.wait_for(
            private_scope(event.self_id, event.user_id), timeout=2
        )
    except Exception as exc:
        logger.warning("无法确定私聊检索范围 ({})", type(exc).__name__)
        return json.dumps({"messages": [], "status": "unavailable"})
    try:
        memories = await asyncio.wait_for(
            _related_memories(scope, str(event.user_id), query),
            timeout=2,
        )
        if memories:
            return json.dumps({"memories": memories}, ensure_ascii=False)
    except Exception as exc:
        logger.warning("长期记忆检索未完成，转查近期聊天 ({})", type(exc).__name__)
    try:
        return await asyncio.wait_for(
            _search_chat_messages(scope, query, event.message_id),
            timeout=3,
        )
    except Exception as exc:
        logger.warning("私聊历史检索未完成 ({})", type(exc).__name__)
        return json.dumps({"messages": [], "status": "unavailable"})


async def search_memory(query: str, event: MessageEvent) -> str:
    query = query.strip()
    if not query:
        raise ValueError("查询词不能为空")
    if isinstance(event, PrivateMessageEvent):
        return await _search_private_memory(query, event)
    if isinstance(event, GroupMessageEvent):
        conversation_id = await storage.conversations.get_or_create_conversation(
            self_id=str(event.self_id),
            message_type="group",
            group_id=str(event.group_id),
        )
        scope = storage.api.ConversationScope(
            self_id=str(event.self_id),
            conversation_id=conversation_id,
            message_type="group",
        )
        return await _search_chat_messages(scope, query, event.message_id)
    raise ValueError("This event is not a chat message")
