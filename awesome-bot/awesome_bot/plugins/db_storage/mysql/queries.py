"""消息查询与保存分开；每次查询都限定机器人和会话。"""

from typing import Literal

from ..schemas import ConversationScope
from .connection import mysql_pool


async def get_recent_message_ids(
    scope: ConversationScope, limit: int, *, exclude_message_id: int | None = None,
) -> list[int]:
    """最近的可见历史消息，只读取 Chroma 需要的 MySQL 内部 ID。"""
    table = "private_messages" if scope.message_type == "private" else "group_messages"
    rows = await mysql_pool.fetch_all(
        query=f"""
            SELECT id FROM {table}
            WHERE conversation_id = :conversation_id AND self_id = :self_id
              AND message_type = :message_type AND recalled_at IS NULL
              AND (:exclude_message_id IS NULL OR message_id IS NULL
                   OR message_id <> :exclude_message_id)
            ORDER BY `time` DESC, id DESC LIMIT :limit
        """,
        values={
            **scope.model_dump(), "exclude_message_id": exclude_message_id, "limit": limit,
        },
    )
    return [row["id"] for row in rows]


async def get_message_by_id(scope: ConversationScope, message_record_id: int):
    table = "private_messages" if scope.message_type == "private" else "group_messages"
    anonymous = "NULL AS anonymous" if scope.message_type == "private" else "anonymous"
    return await mysql_pool.fetch_one(
        query=f"""
            SELECT id, message_id, user_id, sender, {anonymous}, text_content,
                   `time`, direction, message, reply_to_message_id
            FROM {table}
            WHERE id = :message_record_id AND conversation_id = :conversation_id
              AND self_id = :self_id AND message_type = :message_type
              AND recalled_at IS NULL
        """,
        values={**scope.model_dump(), "message_record_id": message_record_id},
    )


async def get_recent_messages(
    self_id: str, message_type: Literal["private", "group"], target_id: str,
    current_message_id: int | None, limit: int = 30,
) -> list[dict]:
    """私聊按对方、群聊按群读取双方消息，排除当前提问与已标记撤回的消息。"""
    if not 1 <= limit <= 100:
        raise ValueError("历史消息数量必须在 1～100 之间")
    if message_type == "private":
        table, target_column, anonymous = "private_messages", "peer_id", "NULL AS anonymous"
    elif message_type == "group":
        table, target_column, anonymous = "group_messages", "group_id", "anonymous"
    else:
        raise ValueError("不支持的消息类型")
    rows = await mysql_pool.fetch_all(
        query=f"""
            SELECT id, message_id, user_id, sender, {anonymous}, direction, message,
                   text_content, `time`, reply_to_message_id
            FROM {table}
            WHERE self_id = :self_id AND {target_column} = :target_id
              AND recalled_at IS NULL
              AND (:current_message_id IS NULL OR message_id IS NULL
                   OR message_id <> :current_message_id)
            ORDER BY `time` DESC, id DESC LIMIT :limit
        """,
        values={
            "self_id": str(self_id), "target_id": str(target_id),
            "current_message_id": current_message_id, "limit": limit,
        },
    )
    return [dict(row) for row in reversed(rows)]
