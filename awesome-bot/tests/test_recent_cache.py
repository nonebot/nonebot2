"""近期消息缓存测试：模拟 Redis 和 SQL，不连接真实服务或发送 QQ 消息。"""

import asyncio
import importlib
import json
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from redis.exceptions import ConnectionError

ROOT = Path(__file__).resolve().parents[1] / "awesome_bot/plugins/db_storage"
PACKAGE = "_recent_cache_subject"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(ROOT)]
sys.modules[PACKAGE] = package

queries = types.ModuleType(f"{PACKAGE}.mysql.queries")
queries.get_recent_messages = AsyncMock()
queries.get_message_by_id = AsyncMock()
sys.modules[queries.__name__] = queries
connection = types.ModuleType(f"{PACKAGE}.redis.connection")
connection.config = types.SimpleNamespace(redis_recent_limit=5, redis_recent_ttl=43200)
connection.redis_pool = None
sys.modules[connection.__name__] = connection
cache = importlib.import_module(f"{PACKAGE}.redis.messages")
Scope = importlib.import_module(f"{PACKAGE}.schemas").ConversationScope


def row(identifier, *, message_id=None, timestamp=None, sender="111", text=None):
    return dict(
        id=identifier,
        message_id=identifier if message_id is None else message_id,
        time=identifier if timestamp is None else timestamp,
        user_id=sender,
        sender={"nickname": f"user-{sender}"},
        anonymous=None,
        direction="outgoing" if sender == "999" else "incoming",
        text_content=text or f"消息{identifier}",
        message=[],
        reply_to_message_id=None,
    )


class RecentCacheTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.values = {}
        self.redis = types.SimpleNamespace(
            get=AsyncMock(side_effect=lambda key: self.values.get(key)),
            set=AsyncMock(side_effect=self.store),
        )
        self.sql = AsyncMock(return_value=[])
        self.by_id = AsyncMock()
        self.scope = Scope(self_id="999", message_type="group", conversation_id=10)
        self.key = cache.cache_key("999", "group", "555")
        self.patches = [
            patch.object(cache, "redis_pool", self.redis),
            patch.object(cache, "read_mysql", self.sql),
            patch.object(cache, "get_message_by_id", self.by_id),
        ]
        for item in self.patches:
            item.start()
        cache._ready_keys.clear()
        cache._locks.clear()

    async def asyncTearDown(self):
        for item in reversed(self.patches):
            item.stop()

    async def store(self, key, value, *, ex):
        self.values[key] = value
        self.assertEqual(ex, 43200)

    async def read(self, current=99, limit=3, bot="999", kind="group", target="555"):
        return await cache.get_recent_messages(bot, kind, target, current, limit)

    def stored_rows(self):
        return json.loads(self.values[self.key])["rows"]

    async def test_cold_fill_keeps_current_in_cache_but_excludes_it_from_context(self):
        self.sql.return_value = [row(1), row(2, sender="222"), row(3, sender="999")]
        first = await self.read(current=3)
        self.assertEqual([item["id"] for item in first], [1, 2])
        self.sql.assert_awaited_once_with("999", "group", "555", None, 5)
        self.assertEqual([item["id"] for item in self.stored_rows()], [1, 2, 3])
        second = await self.read()
        self.assertEqual([item["id"] for item in second], [1, 2, 3])
        self.assertEqual(second[-1]["direction"], "outgoing")
        self.sql.assert_awaited_once()

    async def test_empty_cache_is_valid_and_expired_cache_refills(self):
        self.assertEqual(await self.read(), [])
        self.assertEqual(await self.read(), [])
        self.sql.assert_awaited_once()
        self.values.clear()  # 模拟 TTL 到期。
        self.sql.return_value = [row(1)]
        self.assertEqual(await self.read(), [row(1)])
        self.assertEqual(self.sql.await_count, 2)

    async def test_scopes_do_not_share_cache(self):
        scopes = [
            ("999", "group", "555"),
            ("998", "group", "555"),
            ("999", "group", "556"),
            ("999", "private", "555"),
        ]
        for number, (bot, kind, target) in enumerate(scopes, 1):
            self.sql.return_value = [row(number)]
            await self.read(bot=bot, kind=kind, target=target)
        self.sql.reset_mock()
        for number, (bot, kind, target) in enumerate(scopes, 1):
            result = await self.read(bot=bot, kind=kind, target=target)
            self.assertEqual(result, [row(number)])
        self.sql.assert_not_awaited()

    async def test_cold_write_restores_previous_history(self):
        self.sql.return_value = [row(1), row(2), row(3)]
        await cache.update_recent_messages(self.scope, "555", 3)
        self.assertEqual(await self.read(current=3), [row(1), row(2)])
        self.sql.assert_awaited_once()

    async def test_updates_use_sql_record_deduplicate_sort_and_trim(self):
        self.sql.return_value = [row(i) for i in range(1, 6)]
        await self.read()
        self.by_id.return_value = row(3, text="SQL 中的正文")
        await cache.update_recent_messages(self.scope, "555", 3)
        self.assertEqual(len(self.stored_rows()), 5)
        self.assertEqual(self.stored_rows()[2]["text_content"], "SQL 中的正文")
        self.by_id.return_value = row(6, timestamp=5, sender="999")
        await cache.update_recent_messages(self.scope, "555", 6)
        self.assertEqual([item["id"] for item in self.stored_rows()], [2, 3, 4, 5, 6])
        self.by_id.return_value = row(1)  # 迟到的旧消息不能挤掉较新记录。
        await cache.update_recent_messages(self.scope, "555", 1)
        self.assertEqual([item["id"] for item in self.stored_rows()], [2, 3, 4, 5, 6])
        self.sql.assert_awaited_once()

    async def test_missing_sql_record_is_removed_from_warm_cache(self):
        self.sql.return_value = [row(1), row(2)]
        await self.read()
        self.by_id.return_value = None
        await cache.update_recent_messages(self.scope, "555", 2)
        self.assertEqual(await self.read(), [row(1)])

    async def test_large_context_uses_sql_without_truncating_to_cache_capacity(self):
        self.sql.return_value = [row(i) for i in range(1, 7)]
        self.assertEqual(len(await self.read(limit=6)), 6)
        self.sql.assert_awaited_once_with("999", "group", "555", 99, 6)
        self.redis.get.assert_not_awaited()

    async def test_corrupt_cache_and_process_restart_refill(self):
        self.sql.return_value = [row(1)]
        await self.read()
        self.values[self.key] = "invalid JSON"
        self.assertEqual(await self.read(), [row(1)])
        cache._ready_keys.clear()  # 新进程不能信任停机期间未更新的旧快照。
        self.sql.return_value = [row(2)]
        self.assertEqual(await self.read(), [row(2)])
        self.assertEqual(self.sql.await_count, 3)

    async def test_redis_outage_falls_back_to_mysql(self):
        self.sql.return_value = [row(1)]
        await self.read()
        self.redis.get.side_effect = ConnectionError("Redis unavailable")
        self.redis.set.side_effect = ConnectionError("Redis unavailable")
        self.sql.return_value = [row(1), row(2)]
        self.assertEqual(await self.read(), [row(1), row(2)])
        self.assertNotIn(self.key, cache._ready_keys)

    async def test_failed_update_cannot_resurrect_stale_cache_on_recovery(self):
        self.sql.return_value = [row(1)]
        await self.read()
        self.by_id.return_value = row(2)
        self.redis.set.side_effect = ConnectionError("Redis unavailable")
        await cache.update_recent_messages(self.scope, "555", 2)
        self.assertEqual(self.stored_rows(), [row(1)])
        self.assertNotIn(self.key, cache._ready_keys)
        self.redis.set.side_effect = self.store
        self.sql.return_value = [row(1), row(2)]
        self.assertEqual(await self.read(), [row(1), row(2)])

    async def test_refill_and_new_message_update_are_serialized(self):
        entered, resume = asyncio.Event(), asyncio.Event()

        async def delayed_snapshot(*args):
            entered.set()
            await resume.wait()
            return [row(1)]

        self.sql.side_effect = delayed_snapshot
        read = asyncio.create_task(self.read())
        await entered.wait()
        self.by_id.return_value = row(2)
        update = asyncio.create_task(cache.update_recent_messages(self.scope, "555", 2))
        try:
            await asyncio.sleep(0)
            self.by_id.assert_not_awaited()
            resume.set()
            await asyncio.gather(read, update)
        finally:
            resume.set()
            await asyncio.gather(read, update, return_exceptions=True)
        self.assertEqual(await self.read(), [row(1), row(2)])

    async def test_sql_failure_propagates_and_does_not_create_empty_cache(self):
        self.sql.side_effect = RuntimeError("MySQL unavailable")
        with self.assertRaises(RuntimeError):
            await self.read()
        self.redis.set.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
