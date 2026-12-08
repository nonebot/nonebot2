"""Keep learned group names with the messages that support them."""

from dataclasses import dataclass

from .connection import mysql_pool

_ALIAS_PREFIX = "群内称呼："


@dataclass(frozen=True)
class GroupAliasEvidence:
    user_id: int
    alias: str
    message_ids: tuple[int, ...]


def _group_values(self_id: int, group_id: int) -> dict[str, str]:
    return {"self_id": str(self_id), "group_id": str(group_id)}


async def read_group_aliases(self_id: int, group_id: int) -> list[tuple[str, int]]:
    rows = await mysql_pool.fetch_all(
        """
        SELECT o.description, o.user_id
        FROM conversations AS c
        JOIN profile_observations AS o ON o.conversation_id = c.id
        WHERE c.self_id = :self_id AND c.group_id = :group_id
          AND c.message_type = 'group'
          AND o.usage_scope = 'source_only' AND o.status = 'active'
          AND o.description LIKE :prefix
          AND EXISTS (
              SELECT 1 FROM profile_observation_sources AS s
              WHERE s.observation_id = o.id AND s.group_message_id IS NOT NULL
          )
          AND NOT EXISTS (
              SELECT 1 FROM profile_observation_sources AS s
              JOIN group_messages AS m ON m.id = s.group_message_id
              WHERE s.observation_id = o.id AND m.recalled_at IS NOT NULL
          )
        ORDER BY o.updated_at DESC, o.id DESC
        """,
        {**_group_values(self_id, group_id), "prefix": _ALIAS_PREFIX + "%"},
    )
    return [
        (row["description"].removeprefix(_ALIAS_PREFIX), int(row["user_id"]))
        for row in rows
    ]


async def _lock_group(self_id: int, group_id: int) -> int | None:
    return await mysql_pool.fetch_val(
        """
        SELECT id FROM conversations WHERE self_id = :self_id
          AND message_type = 'group' AND group_id = :group_id FOR UPDATE
        """,
        _group_values(self_id, group_id),
    )


async def _save_observation(conversation_id: int, evidence: GroupAliasEvidence) -> None:
    sources = {
        f"src_{index}": mid for index, mid in enumerate(set(evidence.message_ids))
    }
    if not sources:
        return
    params = ", ".join(f":{name}" for name in sources)
    ids = await mysql_pool.fetch_all(
        f"""
        SELECT id FROM group_messages WHERE conversation_id = :conversation_id
          AND message_id IN ({params}) AND anonymous IS NULL AND recalled_at IS NULL
        """,
        {"conversation_id": conversation_id, **sources},
    )
    # 模型提炼期间可能发生撤回。任一证据失效就放弃这条称呼。
    if len(ids) != len(sources):
        return
    record_ids = {f"msg_{index}": row["id"] for index, row in enumerate(ids)}
    placeholders = ", ".join(f":{name}" for name in record_ids)
    values = {
        "conversation_id": conversation_id,
        "user_id": str(evidence.user_id),
        "description": _ALIAS_PREFIX + evidence.alias,
    }
    exists = await mysql_pool.fetch_val(
        f"""
        SELECT o.id FROM profile_observations AS o
        JOIN profile_observation_sources AS s ON s.observation_id = o.id
        WHERE o.conversation_id = :conversation_id AND o.user_id = :user_id
          AND o.description = :description AND o.status = 'active'
          AND s.group_message_id IN ({placeholders})
        LIMIT 1
        """,
        {**values, **record_ids},
    )
    if exists is not None:
        return
    await mysql_pool.execute(
        "INSERT INTO users (user_id) VALUES (:user_id) "
        "ON DUPLICATE KEY UPDATE user_id = user_id",
        {"user_id": values["user_id"]},
    )
    observation_id = await mysql_pool.execute(
        """
        INSERT INTO profile_observations
            (conversation_id, user_id, description, usage_scope)
        VALUES (:conversation_id, :user_id, :description, 'source_only')
        """,
        values,
    )
    await mysql_pool.execute_many(
        """
        INSERT INTO profile_observation_sources
            (observation_id, conversation_id, group_message_id)
        VALUES (:observation_id, :conversation_id, :group_message_id)
        """,
        [
            {
                "observation_id": observation_id,
                "conversation_id": conversation_id,
                "group_message_id": record_id,
            }
            for record_id in record_ids.values()
        ],
    )


async def save_group_aliases(
    self_id: int, group_id: int, facts: list[GroupAliasEvidence]
) -> None:
    if not facts:
        return
    async with mysql_pool.transaction():
        conversation_id = await _lock_group(self_id, group_id)
        if conversation_id is not None:
            for fact in facts:
                await _save_observation(conversation_id, fact)


async def recall_group_message(self_id: int, group_id: int, message_id: int) -> None:
    async with mysql_pool.transaction():
        conversation_id = await _lock_group(self_id, group_id)
        if conversation_id is None:
            return
        await mysql_pool.execute(
            """
            UPDATE group_messages SET recalled_at = UTC_TIMESTAMP(6)
            WHERE conversation_id = :conversation_id AND message_id = :message_id
              AND recalled_at IS NULL
            """,
            {"conversation_id": conversation_id, "message_id": message_id},
        )
