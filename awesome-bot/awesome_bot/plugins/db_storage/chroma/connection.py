"""本地持久化 Chroma；同步操作放到线程内，所有访问串行执行。"""

import asyncio
from functools import partial
from typing import Callable, TypeVar
from nonebot import get_driver, get_plugin_config, logger
from pathlib import Path
from ..config import Config
from .embeddings import fingerprint


config = get_plugin_config(Config)
_client = None
_collection = None
_lock = asyncio.Lock()
T = TypeVar("T")


def _open():
    import chromadb
    from chromadb.errors import NotFoundError

    global _client, _collection
    if config.chroma_path is None:
        raise RuntimeError("请配置 CHROMA_PATH")
    signature = fingerprint()
    candidate = chromadb.PersistentClient(path=str(config.chroma_path.expanduser().resolve()))
    try:
        collection = candidate.get_collection(config.chroma_collection, embedding_function=None)
    except NotFoundError:
        collection = candidate.create_collection(
            config.chroma_collection, embedding_function=None,
            configuration={"hnsw": {"space": "cosine"}},
            metadata={"embedding_fingerprint": signature, "storage_schema": 1},
        )
    if (collection.metadata or {}).get("embedding_fingerprint") != signature:
        raise RuntimeError("集合向量模型不匹配，请使用新的 CHROMA_COLLECTION 并重新索引")
    if (collection.metadata or {}).get("storage_schema") != 1:
        raise RuntimeError("Chroma 集合不是当前记忆存储格式，请使用独立集合")
    _client, _collection = candidate, collection


async def run(operation: Callable[..., T], *args, **kwargs) -> T:
    if not config.chroma_enabled:
        raise RuntimeError("Chroma 未启用，请配置 CHROMA_ENABLED")
    async with _lock:
        if _collection is None:
            await asyncio.to_thread(_open)
        return await asyncio.to_thread(partial(operation, _collection, *args, **kwargs))


@get_driver().on_startup
async def connect_chroma():
    if config.chroma_enabled:
        await run(lambda collection: collection.count())
        logger.info("ChromaDB 索引已打开")


@get_driver().on_shutdown
async def close_chroma():
    # PersistentClient 的写入自动持久化；不能调用 reset，它会删除数据。
    global _client, _collection
    async with _lock:
        _collection = None
        _client = None
