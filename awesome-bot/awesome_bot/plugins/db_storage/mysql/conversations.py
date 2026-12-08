from .connection import mysql_pool
from databases import Database



async def get_or_create_conversation(self_id: str, message_type: str, user_id: str | None=None, group_id: str | None=None):
    """依赖数据库唯一键，在并发收发中复用同一机器人和同一会话的记录。"""
    values = {
        "self_id": str(self_id),
        "message_type": message_type,
        "user_id": str(user_id) if user_id else None,
        "group_id":str(group_id) if group_id else None,
    }
    if message_type == "private":
        if not user_id or group_id is not None:
            raise ValueError("Private message must have a user_id and no group_id")
    elif message_type == "group":
        if not group_id or user_id is not None:
            raise ValueError("Group message must have a group_id and no user_id")

    async with mysql_pool.transaction():
        await mysql_pool.execute(
            query="""
                INSERT INTO conversations (
                    self_id, message_type, user_id, group_id
                )
                VALUES (
                    :self_id, :message_type, :user_id, :group_id
                )
                ON DUPLICATE KEY UPDATE id = id
            """,
            values=values,
        )
        # 私聊与群聊各有一个空目标字段，<=> 可以把对应的两个 NULL 判为相等。
        conversation_id=await mysql_pool.fetch_val(
            query="""
                SELECT id
                FROM conversations
                WHERE self_id = :self_id
                  AND message_type = :message_type
                  AND user_id <=> :user_id
                  AND group_id <=> :group_id
            """,
            values=values,
        )
        if conversation_id is None:
            raise ValueError("Failed to retrieve conversation ID after insertion")
    return conversation_id
