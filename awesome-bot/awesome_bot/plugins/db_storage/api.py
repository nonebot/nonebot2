"""其他插件的统一入口。Agent 用 require 加载 db_storage 后再导入本模块。

scope 必须由当前事件的机器人和已验证会话生成，不接收模型自由指定的范围。
索引写入从 MySQL 读取正文；检索结果再次回查 MySQL 的归属和有效状态。
"""

from .chroma.memories import delete_memory as delete_memory_index
from .chroma.memories import search_memories as search_index
from .chroma.memories import upsert_memory
from .mysql.connection import mysql_pool
from .schemas import ConversationScope, MemoryHit
from .chroma.messages import search_messages
from .mysql.queries import get_message_by_id as get_message_by_id_mysql
from .mysql.queries import get_recent_messages

__all__ = [
    "ConversationScope", "MemoryHit", "index_memory", "search_memories",
    "delete_memory_index",
    "search_chat_messages",
    "get_recent_messages",
]


async def _read_memory(scope: ConversationScope, memory_id: int):
    return await mysql_pool.fetch_one(
        query="""
            SELECT m.id, m.content
            FROM memories AS m
            JOIN conversations AS c ON c.id = m.conversation_id
            WHERE m.id = :memory_id
              AND c.id = :conversation_id
              AND c.self_id = :self_id
              AND c.message_type = :message_type
              AND m.status = 'active'
              AND (m.valid_from IS NULL OR m.valid_from <= UTC_TIMESTAMP(6))
              AND (m.valid_until IS NULL OR m.valid_until > UTC_TIMESTAMP(6))
        """,
        values={**scope.model_dump(), "memory_id": memory_id},
    )


async def index_memory(scope: ConversationScope, memory_id: int) -> None:
    """为已保存的 MySQL 记忆建立或更新索引；失败可用相同 ID 重试。"""
    row = await _read_memory(scope, memory_id)
    if row is None:
        raise ValueError("当前会话中不存在这条有效记忆")
    await upsert_memory(scope, memory_id, row["content"])


async def search_memories(
    scope: ConversationScope, query: str, top_k: int = 5,
) -> list[MemoryHit]:
    """返回当前会话内仍然有效的记忆；distance 越小越接近，不是概率。"""
    hits = await search_index(scope, query, top_k)
    valid = []
    for hit in hits:
        row = await _read_memory(scope, hit.memory_id)
        if row is not None and row["content"] == hit.content:
            valid.append(hit)
        # 缺失、已失效或正文已更新的索引不返回；更新记忆后需重新 index_memory。
    return valid

async def search_chat_messages(
    scope:ConversationScope,
    query:str,
    top_k:int=5,
)->list[dict]:
    result=await search_messages(
        scope=scope, 
        query=query, 
        top_k=top_k)
    metadata_group=result.get("metadatas")
    if not metadata_group:
        return []
    messages = []
    for metadata in metadata_group[0]:
        if not metadata or metadata.get("record_type") != "message" :
            continue
        message_record_id = int(metadata["message_record_id"])
        row = await get_message_by_id_mysql(
            scope=scope,
            message_record_id=message_record_id,
        )
        if row is None:
            continue

        messages.append({
            "message_record_id": row["id"],
            "user_id": row["user_id"],
            "content": row["text_content"],
            "time": row["time"],
            "direction": row["direction"],
        })
    return messages 
