"""记忆向量增删改查。所有操作必须指定机器人及会话范围。"""

from ..schemas import ConversationScope, MemoryHit
from .connection import run
from .embeddings import encode


def scope_filter(scope: ConversationScope) -> dict:
    return {
        "$and": [
            {"self_id": scope.self_id},
            {"conversation_id": str(scope.conversation_id)},
            {"message_type": scope.message_type},
        ]
    }


def record_id(scope: ConversationScope, memory_id: int) -> str:
    if type(memory_id) is not int or memory_id <= 0:
        raise ValueError("memory_id 必须是 MySQL 记忆表的正整数 ID")
    return f"{scope.self_id}:{scope.message_type}:{scope.conversation_id}:{memory_id}"


async def upsert_memory(scope: ConversationScope, memory_id: int, content: str) -> None:
    identifier = record_id(scope, memory_id)

    def write(collection):
        collection.upsert(
            ids=[identifier],
            documents=[content],
            embeddings=encode([content]),
            metadatas=[
                {
                    "record_type": "memory",
                    "self_id": scope.self_id,
                    "conversation_id": str(scope.conversation_id),
                    "message_type": scope.message_type,
                    "memory_id": str(memory_id),
                }
            ],
        )

    await run(write)


async def search_memories(
    scope: ConversationScope,
    query: str,
    top_k: int = 10,
) -> list[MemoryHit]:
    if not isinstance(query, str) or not query.strip():
        raise ValueError("检索内容不能为空")
    if type(top_k) is not int or not 1 <= top_k <= 20:
        raise ValueError("top_k 必须在 1 到 20 之间")

    def search(collection):
        count = collection.count()
        if count == 0:
            return []
        # 旧记忆没有 record_type；原始消息始终标记为 message。
        where = scope_filter(scope)
        where["$and"].append({"record_type": {"$ne": "message"}})
        result = collection.query(
            query_embeddings=encode([query], query=True),
            where=where,
            n_results=min(top_k, count),
            include=["documents", "metadatas", "distances"],
        )
        return [
            MemoryHit(memory_id=int(meta["memory_id"]), content=text, distance=distance)
            for meta, text, distance in zip(
                result["metadatas"][0],
                result["documents"][0],
                result["distances"][0],
            )
            if meta and meta.get("memory_id") and text
        ]

    return await run(search)


async def delete_memory(scope: ConversationScope, memory_id: int) -> None:
    identifier = record_id(scope, memory_id)
    await run(lambda collection: collection.delete(ids=[identifier]))
