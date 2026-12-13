"""其他插件的统一入口。Agent 用 require 加载 db_storage 后再导入本模块。

scope 必须由当前事件的机器人和已验证会话生成，不接收模型自由指定的范围。
索引写入从 MySQL 读取正文；检索结果再次回查 MySQL 的归属和有效状态。
"""

import hashlib
from uuid import uuid4

from nonebot import get_plugin_config, logger

from .chroma.memories import delete_memory as delete_memory_index
from .chroma.memories import search_memories as search_index
from .chroma.memories import upsert_memory
from .chroma.messages import search_messages
from .config import Config
from .mysql.connection import mysql_pool
from .mysql.queries import (
    can_reply_to_group_message,
    find_recent_group_messages_by_sender,
    get_recent_message_ids,
)
from .mysql.queries import get_message_by_id as get_message_by_id_mysql
from .redis.messages import get_recent_messages
from .schemas import ConversationScope, MemoryHit

config = get_plugin_config(Config)

__all__ = [
    "ConversationScope",
    "MemoryHit",
    "can_reply_to_group_message",
    "delete_memory_index",
    "find_recent_group_messages_by_sender",
    "get_recent_messages",
    "index_memory",
    "read_group_summary",
    "read_private_profile",
    "search_chat_messages",
    "search_memories",
]


async def read_group_summary(self_id: str, group_id: str) -> str:
    from .mysql.memory_review import read_group_summary as read

    return await read(self_id, group_id)


async def read_private_profile(self_id: str, user_id: str) -> str:
    from .mysql.memory_review import profile

    return await profile(self_id, user_id)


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
    scope: ConversationScope,
    query: str,
    top_k: int = 5,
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
    scope: ConversationScope,
    query: str,
    top_k: int | None = None,
    *,
    exclude_message_id: int | None = None,
) -> list[dict]:
    """在当前会话最近的消息中召回最多 10 条，回查有效原文。"""
    trace_id = uuid4().hex[:12]
    logger.debug(
        "[RAG:{}] 开始检索 query={} scope={}",
        trace_id,
        query,
        scope.model_dump(),
    )
    top_k = config.rag_top_k if top_k is None else top_k
    if type(top_k) is not int or not 1 <= top_k <= 20:
        raise ValueError("top_k 必须是 1 到 20 的整数")
    top_k = min(top_k, 10)
    if not query.strip():
        raise ValueError("查询内容不能为空")
    # 先由 MySQL 确定会话内的可见消息，再在限定窗口里做语义排序。
    message_record_ids = await get_recent_message_ids(
        scope,
        config.rag_recent_message_limit,
        exclude_message_id=exclude_message_id,
    )
    if not message_record_ids:
        return []
    eligible = set(message_record_ids)
    result = await search_messages(
        scope=scope,
        query=query,
        top_k=top_k,
        message_record_ids=message_record_ids,
    )
    logger.debug(
        "[RAG:{}] 向量召回 ids={} distances={}",
        trace_id,
        result.get("ids"),
        result.get("distances"),
    )
    metadatas = (result.get("metadatas") or [[]])[0][:top_k]
    if not metadatas:
        logger.info("[RAG:{}] 检索完成：无候选，返回 0 条", trace_id)
        return []
    vector_ids = (result.get("ids") or [[]])[0]
    documents = (result.get("documents") or [[]])[0]
    distances = (result.get("distances") or [[]])[0]
    messages = []
    seen = set()
    for rank, (metadata, document, distance) in enumerate(
        zip(metadatas, documents, distances),
        start=1,
    ):
        vector_id = vector_ids[rank - 1] if rank <= len(vector_ids) else None
        if not metadata or metadata.get("record_type") != "message":
            logger.debug(
                "[RAG:{}] 过滤向量 id={}：缺少消息类型元数据或不是消息记录",
                trace_id,
                vector_id,
            )
            continue
        message_record_id = int(metadata["message_record_id"])
        if message_record_id not in eligible:
            continue
        if message_record_id in seen:
            logger.debug(
                "[RAG:{}] 过滤重复记录 id={}",
                trace_id,
                message_record_id,
            )
            continue
        seen.add(message_record_id)
        row = await get_message_by_id_mysql(
            scope=scope,
            message_record_id=message_record_id,
        )
        if row is None:
            logger.debug(
                "[RAG:{}] 过滤记录 id={}：当前范围内不存在有效原文，可能已删除或撤回",
                trace_id,
                message_record_id,
            )
            continue
        if not row["text_content"]:
            logger.debug(
                "[RAG:{}] 过滤记录 id={}：原文没有文字",
                trace_id,
                message_record_id,
            )
            continue
        current_content = row["text_content"].strip()
        content_hash = metadata.get("content_hash")
        unchanged = (
            hashlib.sha256(current_content.encode()).hexdigest() == content_hash
            if content_hash is not None
            else current_content == document
        )
        if not unchanged:
            # 新片段以整条原文的哈希校验；旧索引继续比较完整原文。
            logger.debug(
                "[RAG:{}] 过滤记录 id={}：向量中的正文与 MySQL 不一致",
                trace_id,
                message_record_id,
            )
            continue

        messages.append(
            {
                "trace_id": trace_id,
                "vector_id": vector_id,
                "self_id": scope.self_id,
                "message_type": scope.message_type,
                "conversation_id": scope.conversation_id,
                "source_table": (
                    "group_messages"
                    if scope.message_type == "group"
                    else "private_messages"
                ),
                "message_record_id": row["id"],
                "message_id": row["message_id"],
                "user_id": row["user_id"],
                "content": row["text_content"],
                "time": row["time"],
                "direction": row["direction"],
                "vector_distance": distance,
                "retrieval_rank": rank,
            }
        )
    for final_rank, item in enumerate(messages, start=1):
        logger.debug(
            "[RAG:{}] 最终第{}名 vector_id={} table={} conversation={} "
            "record_id={} qq_message_id={} sender={} time={} "
            "原召回排名={} distance={} 正文预览={}",
            trace_id,
            final_rank,
            item["vector_id"],
            item["source_table"],
            item["conversation_id"],
            item["message_record_id"],
            item["message_id"],
            item["user_id"],
            item["time"],
            item["retrieval_rank"],
            item["vector_distance"],
            item["content"][:80],
        )
    logger.info(
        "[RAG:{}] 检索完成：窗口 {} 条，召回 {} 条，返回 {} 条",
        trace_id,
        len(message_record_ids),
        len(metadatas),
        len(messages),
    )
    return messages
