"""近期聊天缓存；MySQL 是数据来源，Redis 失败时回退到 MySQL。

当前部署为单个 NoneBot 进程。会话锁保护缓存回填和更新的先后顺序；
进程首次访问、缓存写入失败后均重新从 MySQL 加载，避免沿用过期快照。
"""

import asyncio
import json
from typing import Any, Literal
from weakref import WeakValueDictionary

from nonebot import logger
from redis.exceptions import RedisError

from ..mysql.queries import get_message_by_id  # noqa: TID252
from ..mysql.queries import get_recent_messages as read_mysql  # noqa: TID252
from ..schemas import ConversationScope  # noqa: TID252
from .connection import config, redis_pool

_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
_ready_keys: set[str] = set()
_MAX_HISTORY_LIMIT = 100


def cache_key(self_id: str, message_type: str, target_id: str) -> str:
    if message_type not in {"private", "group"}:
        raise ValueError("不支持的消息类型")
    return f"awesome_bot:recent:v1:{self_id}:{message_type}:{target_id}"


def _lock(key: str) -> asyncio.Lock:
    return _locks.setdefault(key, asyncio.Lock())


async def invalidate_recent_messages(
    self_id: str, message_type: str, target_id: str
) -> None:
    key = cache_key(self_id, message_type, target_id)
    async with _lock(key):
        _ready_keys.discard(key)


async def _read(key: str) -> dict[str, Any] | None:
    # 重启后先从 MySQL 校准一次，也覆盖停机期间的数据库变更。
    if key not in _ready_keys:
        return None
    try:
        raw = await redis_pool.get(key)
        if raw is None:
            return None
        snapshot = json.loads(raw)
    except (RedisError, ValueError, TypeError):
        _ready_keys.discard(key)
        logger.exception("近期消息缓存读取失败，将从 MySQL 加载")
        return None
    if (
        not isinstance(snapshot, dict)
        or snapshot.get("capacity") != config.redis_recent_limit
        or not isinstance(snapshot.get("complete"), bool)
        or not isinstance(snapshot.get("rows"), list)
    ):
        return None
    required = {
        "id",
        "message_id",
        "time",
        "user_id",
        "sender",
        "direction",
        "text_content",
        "message",
    }
    if any(
        not isinstance(row, dict) or not required <= row.keys()
        for row in snapshot["rows"]
    ):
        return None
    return snapshot


async def _store(key: str, rows: list[dict], *, complete: bool) -> None:
    snapshot = {
        "capacity": config.redis_recent_limit,
        "complete": complete,
        "rows": rows,
    }
    await redis_pool.set(
        key,
        json.dumps(snapshot, ensure_ascii=False),
        ex=config.redis_recent_ttl,
    )
    _ready_keys.add(key)


async def get_recent_messages(
    self_id: str,
    message_type: Literal["private", "group"],
    target_id: str,
    current_message_id: int | None,
    limit: int = 30,
) -> list[dict]:
    """保持原查询接口：按时间返回近期消息，并排除当前提问。"""
    if not 1 <= limit <= _MAX_HISTORY_LIMIT:
        error = "历史消息数量必须在 1 到 100 之间"
        raise ValueError(error)
    key = cache_key(self_id, message_type, target_id)
    # 缓存还需容纳当前提问；请求太多时直接走完整数据库查询。
    if limit >= config.redis_recent_limit:
        return await read_mysql(
            self_id,
            message_type,
            target_id,
            current_message_id,
            limit,
        )

    async with _lock(key):
        snapshot = await _read(key)
        if snapshot is None:
            rows = await read_mysql(
                self_id,
                message_type,
                target_id,
                None,
                config.redis_recent_limit,
            )
            complete = len(rows) < config.redis_recent_limit
            try:
                await _store(key, rows, complete=complete)
            except (RedisError, ValueError, TypeError):
                _ready_keys.discard(key)
                logger.exception("近期消息缓存回填失败，本次继续使用 MySQL 结果")
        else:
            rows, complete = snapshot["rows"], snapshot["complete"]

        history = [
            row
            for row in rows
            if current_message_id is None or row["message_id"] != current_message_id
        ]
        if complete or len(history) >= limit:
            return history[-limit:]
        return await read_mysql(
            self_id,
            message_type,
            target_id,
            current_message_id,
            limit,
        )


async def update_recent_messages(
    scope: ConversationScope,
    target_id: str,
    message_record_id: int,
) -> None:
    """SQL 提交后更新缓存；重复上报按内部 ID 替换，以 SQL 实际保存值为准。"""
    key = cache_key(scope.self_id, scope.message_type, target_id)
    async with _lock(key):
        try:
            snapshot = await _read(key)
            if snapshot is None:
                # 缓存缺失时恢复完整近期窗口，不能只放新消息，否则会丢失上下文。
                rows = await read_mysql(
                    scope.self_id,
                    scope.message_type,
                    target_id,
                    None,
                    config.redis_recent_limit,
                )
                complete = len(rows) < config.redis_recent_limit
            else:
                row = await get_message_by_id(scope, message_record_id)
                rows = [
                    item for item in snapshot["rows"] if item["id"] != message_record_id
                ]
                if row is not None:
                    rows.append(dict(row))
                rows.sort(key=lambda item: (item["time"], item["id"]))
                complete = (
                    snapshot["complete"] and len(rows) < config.redis_recent_limit
                )
                rows = rows[-config.redis_recent_limit :]
            await _store(key, rows, complete=complete)
        except Exception:  # noqa: BLE001 -- 缓存失败不能把已提交的 SQL 当作保存失败。
            # Redis 恢复后也不能读取这份旧快照，必须重新从 SQL 加载。
            _ready_keys.discard(key)
            logger.exception(
                "消息已存入 MySQL，但近期缓存更新失败；下次读取将回查 MySQL"
            )
