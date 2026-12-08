"""消息查询与保存分开；每次查询都限定机器人和会话。"""

from dataclasses import dataclass
from typing import Literal

from ..schemas import ConversationScope
from .connection import mysql_pool


@dataclass(frozen=True)
class GroupReplyTarget:
    group_id: int
    message_id: int
    text: str


async def find_recent_group_messages_by_sender(
    self_id: int,
    user_id: int,
    *,
    since: int,
    group_id: int | None = None,
) -> list[GroupReplyTarget]:
    """At most one recent, visible text message per group for this sender."""
    rows = await mysql_pool.fetch_all(
        query="""
            SELECT group_id, message_id, text_content
            FROM (
                SELECT m.group_id, m.message_id, m.text_content, m.`time`, m.id,
                    ROW_NUMBER() OVER (
                        PARTITION BY m.conversation_id ORDER BY m.`time` DESC, m.id DESC
                    ) AS newest
                FROM conversations AS c
                JOIN group_messages AS m ON m.conversation_id = c.id
                WHERE c.self_id = :self_id AND c.message_type = 'group'
                  AND (:group_id IS NULL OR c.group_id = :group_id)
                  AND m.user_id = :user_id AND m.direction = 'incoming'
                  AND m.anonymous IS NULL AND m.recalled_at IS NULL
                  AND m.message_id IS NOT NULL AND m.`time` >= :since
                  AND TRIM(m.text_content) <> ''
            ) AS recent
            WHERE newest = 1
            ORDER BY `time` DESC, id DESC LIMIT 5
        """,
        values={
            "self_id": str(self_id),
            "user_id": str(user_id),
            "since": since,
            "group_id": str(group_id) if group_id is not None else None,
        },
    )
    return [
        GroupReplyTarget(int(row["group_id"]), row["message_id"], row["text_content"])
        for row in rows
    ]


async def can_reply_to_group_message(self_id: int, target: GroupReplyTarget) -> bool:
    """桥接回复发送前确认原消息仍可见，且小黎尚未发出有效引用回复。"""
    return bool(
        await mysql_pool.fetch_val(
            query="""
            SELECT 1 FROM group_messages AS original
            WHERE original.self_id = :self_id AND original.group_id = :group_id
              AND original.message_id = :message_id AND original.recalled_at IS NULL
              AND NOT EXISTS (
                  SELECT 1 FROM group_messages AS reply
                  WHERE reply.conversation_id = original.conversation_id
                    AND reply.direction = 'outgoing'
                    AND reply.reply_to_message_id = original.message_id
                    AND reply.recalled_at IS NULL
              )
            LIMIT 1
        """,
            values={
                "self_id": str(self_id),
                "group_id": str(target.group_id),
                "message_id": target.message_id,
            },
        )
    )


async def get_recent_message_ids(
    scope: ConversationScope,
    limit: int,
    *,
    exclude_message_id: int | None = None,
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
            **scope.model_dump(),
            "exclude_message_id": exclude_message_id,
            "limit": limit,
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
    self_id: str,
    message_type: Literal["private", "group"],
    target_id: str,
    current_message_id: int | None,
    limit: int = 30,
) -> list[dict]:
    """私聊按对方、群聊按群读取双方消息，排除当前提问与已标记撤回的消息。"""
    if not 1 <= limit <= 100:
        raise ValueError("历史消息数量必须在 1～100 之间")
    if message_type == "private":
        table, target_column, anonymous = (
            "private_messages",
            "peer_id",
            "NULL AS anonymous",
        )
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
            "self_id": str(self_id),
            "target_id": str(target_id),
            "current_message_id": current_message_id,
            "limit": limit,
        },
    )
    # SQL 先取最新窗口，调用方按正序读取来恢复对话顺序。
    return [dict(row) for row in reversed(rows)]
