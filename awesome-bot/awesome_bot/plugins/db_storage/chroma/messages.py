"""维护聊天原文的向量副本，查询时只在调用方提供的近期窗口内排序。"""

import hashlib

from ..schemas import ConversationScope  # noqa: TID252 - dynamic test package
from .connection import run
from .embeddings import encode, split_text


def _record_id(scope: ConversationScope, message_record_id: int) -> str:
    return (
        f"message:{scope.self_id}:{scope.message_type}:"
        f"{scope.conversation_id}:{message_record_id}"
    )


async def upsert_message(
    scope: ConversationScope,
    message_record_id: int,
    content: str,
    user_id: str,
    time: int,
) -> bool:
    # 没有文字的消息暂时不生成向量
    content = content.strip()
    if not content:
        return False

    identifier = _record_id(scope, message_record_id)

    def write(collection):
        chunks = split_text(content)
        vectors = encode(chunks)
        identifiers = [
            identifier if index == 0 else f"{identifier}:chunk:{index}"
            for index in range(len(chunks))
        ]
        metadata = {
            "record_type": "message",
            "self_id": scope.self_id,
            "message_type": scope.message_type,
            "conversation_id": str(scope.conversation_id),
            "message_record_id": str(message_record_id),
            "user_id": str(user_id),
            "time": time,
            "content_hash": hashlib.sha256(content.encode()).hexdigest(),
        }
        previous = collection.get(
            where={
                "$and": [
                    {"record_type": "message"},
                    {"self_id": scope.self_id},
                    {"message_type": scope.message_type},
                    {"conversation_id": str(scope.conversation_id)},
                    {"message_record_id": str(message_record_id)},
                ]
            },
            include=[],
        )["ids"]
        collection.upsert(
            ids=identifiers,
            documents=chunks,
            embeddings=vectors,
            metadatas=[metadata] * len(chunks),
        )
        if stale := set(previous) - set(identifiers):
            collection.delete(ids=list(stale))

    await run(write)
    return True


async def delete_orphaned_group_messages(
    scope: ConversationScope, valid_record_ids: set[int]
) -> int:
    """Remove group vectors whose MySQL source was summarized and deleted."""
    if scope.message_type != "group":
        raise ValueError("只能清理群聊原文索引")

    def delete(collection) -> int:  # noqa: ANN001 - Chroma run callback
        result = collection.get(
            where={
                "$and": [
                    {"record_type": "message"},
                    {"self_id": scope.self_id},
                    {"message_type": "group"},
                    {"conversation_id": str(scope.conversation_id)},
                ]
            },
            include=["metadatas"],
        )
        stale = []
        for identifier, metadata in zip(result["ids"], result["metadatas"]):
            source = metadata.get("message_record_id") if metadata else None
            if (
                source is not None
                and str(source).isdecimal()
                and int(source) not in valid_record_ids
            ):
                stale.append(identifier)
        for start in range(0, len(stale), 1000):
            collection.delete(ids=stale[start : start + 1000])
        return len(stale)

    return await run(delete)


async def search_messages(
    scope: ConversationScope,
    query: str,
    top_k: int = 10,
    *,
    message_record_ids: list[int],
):
    query = query.strip()
    if not query:
        raise ValueError("查询内容不能为空")
    if type(top_k) is not int or not 1 <= top_k <= 100:
        raise ValueError("召回数量必须是 1 到 100 的整数")
    if not message_record_ids:
        return {"ids": [[]], "documents": [[]], "metadatas": [[]], "distances": [[]]}

    def search(collection):
        scope_filter = [
            {"record_type": "message"},
            {"self_id": scope.self_id},
            {"message_type": scope.message_type},
            {"conversation_id": str(scope.conversation_id)},
        ]
        # MySQL 决定可见窗口；再找出这些消息对应的全部片段 ID。
        vector_ids = collection.get(
            where={
                "$and": [
                    *scope_filter,
                    {
                        "message_record_id": {
                            "$in": [str(i) for i in message_record_ids]
                        }
                    },
                ]
            },
            include=[],
        )["ids"]
        if not vector_ids:
            return {
                "ids": [[]],
                "documents": [[]],
                "metadatas": [[]],
                "distances": [[]],
            }
        vectors = encode([query], query=True)
        size = min(len(vector_ids), max(top_k * 2, top_k))
        while True:
            results = collection.query(
                query_embeddings=vectors,
                ids=vector_ids,
                n_results=size,
                where={"$and": scope_filter},
                include=["documents", "metadatas", "distances"],
            )
            metadatas = results["metadatas"][0]
            seen = set()
            selected = []
            for index, metadata in enumerate(metadatas):
                record_id = metadata.get("message_record_id") if metadata else None
                if record_id is not None and record_id not in seen:
                    seen.add(record_id)
                    selected.append(index)
                    if len(selected) == top_k:
                        break
            if len(selected) >= top_k or size == len(vector_ids):
                return {
                    field: [[results[field][0][index] for index in selected]]
                    for field in ("ids", "documents", "metadatas", "distances")
                }
            size = min(len(vector_ids), size * 2)

    return await run(search)
