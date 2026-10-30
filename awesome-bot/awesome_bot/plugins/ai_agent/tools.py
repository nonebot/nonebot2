from nonebot import require
from nonebot.adapters.onebot.v11 import MessageEvent, PrivateMessageEvent, GroupMessageEvent
from openai.types.chat import ChatCompletionToolUnionParam
import json

storage=require("db_storage")

TOOLS: list[ChatCompletionToolUnionParam]= [
    {
        "type": "function",
        "function": {
            "name": "search_memory",
            "description": (
                "检索当前会话的长期记忆。"
                "当需要回忆以前聊过的事情、用户偏好或约定时使用。"
                "没有检索结果时，不要编造记忆。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "需要回忆的内容或查询关键词",
                    }
                },
                "required": ["query"],
                "additionalProperties": False,
            },
        },
    }
]

# # 程序实际执行的工具函数
# async def search_memory(query: str, event: MessageEvent) -> str:
#     if not isinstance(query, str) or not query.strip():
#         raise ValueError("查询词不能为空")

#     # 根据真实消息事件确定会话，不能让模型指定查询谁的记录
#     if isinstance(event, PrivateMessageEvent):
#         conversation_id = (
#             await storage.conversations.get_or_create_conversation(
#                 self_id=str(event.self_id),
#                 message_type="private",
#                 user_id=str(event.user_id),
#             )
#         )
#     elif isinstance(event, GroupMessageEvent):
#         conversation_id = (
#             await storage.conversations.get_or_create_conversation(
#                 self_id=str(event.self_id),
#                 message_type="group",
#                 group_id=str(event.group_id),
#             )
#         )
#     else:
#         raise ValueError("不支持的消息事件类型")

#     scope = storage.api.ConversationScope(
#         self_id=str(event.self_id),
#         conversation_id=conversation_id,
#         message_type=event.message_type,
#     )

#     hits = await storage.api.search_memories(
#         scope=scope,
#         query=query.strip(),
#         top_k=5,
#     )

#     return json.dumps(
#         {"memories": [hit.model_dump() for hit in hits]},
#         ensure_ascii=False,
#     )

#查询的是聊天记录
async def search_chat_messages(query: str, event: MessageEvent) -> str:
    if not isinstance(query, str) or not query.strip():
        raise ValueError("查询词不能为空")

    if isinstance(event, PrivateMessageEvent):
        conversation_id = (
            await storage.conversations.get_or_create_conversation(
                self_id=str(event.self_id),
                message_type="private",
                user_id=str(event.user_id),
            )
        )
    elif isinstance(event, GroupMessageEvent):
        conversation_id = (
            await storage.conversations.get_or_create_conversation(
                self_id=str(event.self_id),
                message_type="group",
                group_id=str(event.group_id),
            )
        )
    else:
        raise ValueError("不支持的消息事件类型")

    scope = storage.api.ConversationScope(
        self_id=str(event.self_id),
        conversation_id=conversation_id,
        message_type=event.message_type,
    )

    hits = await storage.api.search_chat_messages(
        scope=scope,
        query=query.strip(),
        top_k=5,
    )

    return json.dumps(
        {"messages": hits},
        ensure_ascii=False,
    )
