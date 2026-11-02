from ..schemas import ConversationScope
from .connection import run
from .embeddings import encode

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

    # 同一条消息始终使用相同的索引 ID
    identifier = (
        f"message:{scope.self_id}:{scope.message_type}:"
        f"{scope.conversation_id}:{message_record_id}"
    )

    def write(collection):
        # BGE 将文字转换成向量
        vectors = encode([content])

        # 保存向量、文字副本和来源信息
        collection.upsert(
            ids=[identifier],
            documents=[content],
            embeddings=vectors,
            metadatas=[{
                "record_type": "message",
                "self_id": scope.self_id,
                "message_type": scope.message_type,
                "conversation_id": str(scope.conversation_id),
                "message_record_id": str(message_record_id),
                "user_id": str(user_id),
                "time": time,
            }],
        )

    await run(write)
    return True

async def search_messages(
    scope: ConversationScope,
    query: str,
    top_k: int = 40,
):
    query = query.strip()
    if not query:
        raise ValueError("查询内容不能为空")
    if type(top_k) is not int or not 1 <= top_k <= 100:
        raise ValueError("召回数量必须是 1 到 100 的整数")

    def search(collection):
        count = collection.count()
        if count == 0:
            return {"ids": [[]], "documents": [[]], "metadatas": [[]], "distances": [[]]}
        vectors = encode([query], query=True)
        results = collection.query(
            query_embeddings=vectors,
            n_results=min(top_k, count),
            where={
                "$and": [
                    {"record_type": "message"},
                    {"self_id": scope.self_id},
                    {"message_type": scope.message_type},
                    {"conversation_id": str(scope.conversation_id)},
                ]
            },
            include=["documents", "metadatas", "distances"],
        )

        return results

    return await run(search)
