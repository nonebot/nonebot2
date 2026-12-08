"""Private memories and their verified sources, backed by MySQL."""

from typing import Literal

from ..schemas import ConversationScope
from .connection import mysql_pool

MemoryType = Literal["fact", "preference", "event", "other"]


def _owner(scope: ConversationScope, user_id: str) -> dict:
    if scope.message_type != "private":
        raise ValueError("Long-term memory writes require a private conversation")
    return {**scope.model_dump(), "user_id": user_id}


async def _lock_owner(values: dict) -> None:
    owner = await mysql_pool.fetch_val(
        """
        SELECT id FROM conversations
        WHERE id = :conversation_id AND self_id = :self_id
          AND message_type = :message_type AND user_id = :user_id
        FOR UPDATE
        """,
        values,
    )
    if owner is None:
        raise ValueError("The private conversation does not belong to this user")


async def _sources(values: dict, ids: set[int], *, platform_ids: bool) -> list[dict]:
    if not ids:
        return []
    column = "p.message_id" if platform_ids else "p.id"
    params = {f"source_{i}": value for i, value in enumerate(sorted(ids))}
    placeholders = ", ".join(f":{name}" for name in params)
    rows = await mysql_pool.fetch_all(
        f"""
        SELECT p.id, p.text_content
        FROM private_messages AS p
        WHERE p.conversation_id = :conversation_id AND p.self_id = :self_id
          AND p.message_type = :message_type AND p.peer_id = :user_id
          AND p.user_id = :user_id AND p.direction = 'incoming'
          AND p.recalled_at IS NULL AND {column} IN ({placeholders})
          AND NOT EXISTS (
              SELECT 1 FROM memory_sources AS s
              JOIN memories AS m ON m.id = s.memory_id
              WHERE s.conversation_id = p.conversation_id
                AND s.private_message_id = p.id AND m.status <> 'active'
          )
        ORDER BY p.id
        """,
        {**values, **params},
    )
    return [dict(row) for row in rows]


async def load_sources(
    scope: ConversationScope,
    user_id: str,
    message_ids: set[int],
) -> list[dict]:
    return await _sources(_owner(scope, user_id), message_ids, platform_ids=True)


async def list_memories(
    scope: ConversationScope,
    user_id: str,
    *,
    limit: int = 20,
    offset: int = 0,
) -> list[dict]:
    rows = await mysql_pool.fetch_all(
        """
        SELECT m.id, m.content, m.memory_type
        FROM memories AS m JOIN conversations AS c ON c.id = m.conversation_id
        WHERE c.id = :conversation_id AND c.self_id = :self_id
          AND c.message_type = :message_type AND c.user_id = :user_id
          AND m.user_id = :user_id AND m.status = 'active'
          AND (m.valid_from IS NULL OR m.valid_from <= UTC_TIMESTAMP(6))
          AND (m.valid_until IS NULL OR m.valid_until > UTC_TIMESTAMP(6))
        ORDER BY m.updated_at DESC, m.id DESC LIMIT :limit OFFSET :offset
        """,
        {**_owner(scope, user_id), "limit": limit, "offset": offset},
    )
    return [dict(row) for row in rows]


async def _change_status(values: dict, memory_id: int, status: str) -> None:
    await mysql_pool.execute(
        """
        UPDATE memories SET status = :status, revision = revision + 1
        WHERE id = :memory_id AND conversation_id = :conversation_id
          AND user_id = :user_id AND status = 'active'
        """,
        {
            "conversation_id": values["conversation_id"],
            "user_id": values["user_id"],
            "memory_id": memory_id,
            "status": status,
        },
    )


async def forget_memory(scope: ConversationScope, user_id: str, memory_id: int) -> bool:
    values = _owner(scope, user_id)
    async with mysql_pool.transaction():
        await _lock_owner(values)
        if not await _active_memory(values, memory_id):
            return False
        await _change_status(values, memory_id, "deleted")
    return True


async def recall_message(
    scope: ConversationScope,
    user_id: str,
    message_id: int,
) -> list[int]:
    """撤回原文和失效其关联记忆在同一事务内完成。"""
    values = _owner(scope, user_id)
    async with mysql_pool.transaction():
        await _lock_owner(values)
        source_id = await mysql_pool.fetch_val(
            """
            SELECT id FROM private_messages
            WHERE conversation_id = :conversation_id AND self_id = :self_id
              AND message_type = :message_type AND peer_id = :user_id
              AND user_id = :user_id AND direction = 'incoming'
              AND message_id = :message_id
            """,
            {**values, "message_id": message_id},
        )
        if source_id is None:
            return []
        await mysql_pool.execute(
            """
            UPDATE private_messages SET recalled_at = UTC_TIMESTAMP(6)
            WHERE id = :source_id AND recalled_at IS NULL
            """,
            {"source_id": source_id},
        )
        rows = await mysql_pool.fetch_all(
            """
            SELECT m.id FROM memory_sources AS s
            JOIN memories AS m ON m.id = s.memory_id AND m.conversation_id = s.conversation_id
            WHERE s.conversation_id = :conversation_id AND s.private_message_id = :source_id
              AND m.user_id = :user_id AND m.status = 'active'
            """,
            {
                "conversation_id": scope.conversation_id,
                "source_id": source_id,
                "user_id": user_id,
            },
        )
        memory_ids = [int(row["id"]) for row in rows]
        for memory_id in memory_ids:
            await _change_status(values, memory_id, "deleted")
    return memory_ids


async def _active_memory(values: dict, memory_id: int) -> bool:
    return (
        await mysql_pool.fetch_val(
            """
        SELECT id FROM memories
        WHERE id = :memory_id AND conversation_id = :conversation_id
          AND user_id = :user_id AND status = 'active'
        """,
            {
                "conversation_id": values["conversation_id"],
                "user_id": values["user_id"],
                "memory_id": memory_id,
            },
        )
        is not None
    )


async def save_memory(
    scope: ConversationScope,
    user_id: str,
    content: str,
    memory_type: MemoryType,
    source_ids: set[int],
    *,
    replace_id: int | None = None,
) -> tuple[int, int | None]:
    """检查来源、合并重复正文，再按需替换旧记忆，操作共用一次事务。"""
    values = _owner(scope, user_id)
    target = {"conversation_id": scope.conversation_id, "user_id": user_id}
    async with mysql_pool.transaction():
        await _lock_owner(values)
        sources = await _sources(values, source_ids, platform_ids=False)
        if not sources or {row["id"] for row in sources} != source_ids:
            raise ValueError(
                "Memory sources are missing or outside this private conversation"
            )
        if replace_id is not None and not await _active_memory(values, replace_id):
            raise ValueError("The memory to correct is no longer active")

        memory_id = await mysql_pool.fetch_val(
            """
            SELECT id FROM memories
            WHERE conversation_id = :conversation_id AND user_id = :user_id
              AND CAST(content AS BINARY) = CAST(:content AS BINARY) AND status = 'active'
              AND (valid_from IS NULL OR valid_from <= UTC_TIMESTAMP(6))
              AND (valid_until IS NULL OR valid_until > UTC_TIMESTAMP(6))
            ORDER BY id LIMIT 1
            """,
            {**target, "content": content},
        )
        if memory_id is None:
            await mysql_pool.execute(
                """
                INSERT INTO users (user_id) VALUES (:user_id)
                ON DUPLICATE KEY UPDATE user_id = user_id
                """,
                {"user_id": user_id},
            )
            memory_id = await mysql_pool.execute(
                """
                INSERT INTO memories (conversation_id, user_id, content, memory_type)
                VALUES (:conversation_id, :user_id, :content, :memory_type)
                """,
                {**target, "content": content, "memory_type": memory_type},
            )

        await mysql_pool.execute_many(
            """
            INSERT INTO memory_sources (memory_id, conversation_id, private_message_id)
            VALUES (:memory_id, :conversation_id, :source_id)
            ON DUPLICATE KEY UPDATE id = id
            """,
            [
                {
                    "memory_id": memory_id,
                    "conversation_id": scope.conversation_id,
                    "source_id": source_id,
                }
                for source_id in sorted(source_ids)
            ],
        )
        if replace_id is not None and replace_id != memory_id:
            await _change_status(values, replace_id, "superseded")
            return int(memory_id), replace_id
    return int(memory_id), None
