"""隔离测试：不启动 NoneBot，不连接 MySQL，不修改真实 Chroma 数据。"""

import asyncio
import importlib
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "_storage_test_subject"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(ROOT / "awesome_bot/plugins/db_storage")]
sys.modules[PACKAGE] = package
Config = importlib.import_module(f"{PACKAGE}.config").Config
config = Config(
    mysql_host="localhost",
    mysql_port=3306,
    mysql_user="test",
    mysql_password="test",
    mysql_db="test",
    chroma_enabled=True,
    chroma_collection="test_memories",
    embedding_cpu_threads=1,
    embedding_query_prefix="测试查询：",
    chroma_path=Path("/tmp/unused-storage-test"),
    embedding_model_path=Path("/home/zjq/project/rag/models/bge-base-zh-v1.5"),
)
driver = types.SimpleNamespace(on_startup=lambda fn: fn, on_shutdown=lambda fn: fn)
with (
    patch("nonebot.get_plugin_config", return_value=config),
    patch("nonebot.get_driver", return_value=driver),
):
    schemas = importlib.import_module(f"{PACKAGE}.schemas")
    chroma = importlib.import_module(f"{PACKAGE}.chroma.connection")
    vectors = importlib.import_module(f"{PACKAGE}.chroma.memories")
    embeddings = importlib.import_module(f"{PACKAGE}.chroma.embeddings")
    mysql = types.ModuleType(f"{PACKAGE}.mysql.connection")
    mysql.mysql_pool = types.SimpleNamespace(fetch_one=AsyncMock())
    sys.modules[mysql.__name__] = mysql
    api = importlib.import_module(f"{PACKAGE}.api")

Scope = schemas.ConversationScope


def scope(bot="111", conversation=1, kind="private"):
    return Scope(self_id=bot, conversation_id=conversation, message_type=kind)


def fake_encode(texts, *, query=False):
    return [[1.0, 0.0, 0.0] if "茶" in text else [0.0, 1.0, 0.0] for text in texts]


class StorageTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        config.chroma_path = Path(self.temp.name)
        chroma._client = chroma._collection = None
        chroma._lock = asyncio.Lock()
        self.fingerprint = patch.object(
            chroma, "fingerprint", return_value="test-model"
        )
        self.encode = patch.object(vectors, "encode", side_effect=fake_encode)
        self.fingerprint.start()
        self.encode.start()

    async def asyncTearDown(self):
        await chroma.close_chroma()
        self.encode.stop()
        self.fingerprint.stop()
        self.temp.cleanup()

    async def test_chroma_isolation_update_delete_and_persistence(self):
        a, b, c, d = (
            scope(),
            scope(conversation=2),
            scope(bot="222"),
            scope(kind="group"),
        )
        self.assertEqual(await vectors.search_memories(a, "茶"), [])
        for current in (a, b, c, d):
            await vectors.upsert_memory(current, 1, "喜欢喝茶")
        hits = await vectors.search_memories(a, "茶")
        self.assertEqual(len(hits), 1)
        await vectors.upsert_memory(a, 1, "喜欢咖啡")
        await chroma.close_chroma()
        self.assertEqual(
            (await vectors.search_memories(a, "咖啡"))[0].content, "喜欢咖啡"
        )
        await vectors.delete_memory(a, 1)
        self.assertEqual(await vectors.search_memories(a, "茶"), [])
        self.assertEqual(len(await vectors.search_memories(b, "茶")), 1)
        self.assertEqual(len(await vectors.search_memories(c, "茶")), 1)
        self.assertEqual(len(await vectors.search_memories(d, "茶")), 1)

    async def test_model_mismatch_and_input_validation(self):
        await vectors.upsert_memory(scope(), 1, "茶")
        await chroma.close_chroma()
        with patch.object(chroma, "fingerprint", return_value="different-model"):
            with self.assertRaisesRegex(RuntimeError, "模型不匹配"):
                await vectors.search_memories(scope(), "茶")
        for args in [("", 5), ("茶", 0), ("茶", 21)]:
            with self.assertRaises(ValueError):
                await vectors.search_memories(scope(), *args)
        with self.assertRaises(ValueError):
            await vectors.delete_memory(scope(), 0)

    async def test_api_rechecks_mysql_and_skips_stale_index(self):
        hits = [
            schemas.MemoryHit(memory_id=i, content="旧正文", distance=0.1)
            for i in (1, 2, 3)
        ]
        with (
            patch.object(api, "search_index", AsyncMock(return_value=hits)),
            patch.object(
                api,
                "_read_memory",
                AsyncMock(
                    side_effect=[None, {"content": "新正文"}, {"content": "旧正文"}]
                ),
            ),
        ):
            result = await api.search_memories(scope(), "测试")
            self.assertEqual([hit.memory_id for hit in result], [3])
        with (
            patch.object(api, "_read_memory", AsyncMock(return_value=None)),
            patch.object(api, "upsert_memory", AsyncMock()) as write,
        ):
            with self.assertRaises(ValueError):
                await api.index_memory(scope(), 999)
            write.assert_not_awaited()
        mysql.mysql_pool.fetch_one.reset_mock()
        await api._read_memory(scope(), 8)
        call = mysql.mysql_pool.fetch_one.call_args.kwargs
        self.assertEqual(call["values"], {**scope().model_dump(), "memory_id": 8})
        for clause in (
            "c.self_id = :self_id",
            "c.message_type = :message_type",
            "c.id = :conversation_id",
            "m.status = 'active'",
            "UTC_TIMESTAMP",
        ):
            self.assertIn(clause, call["query"])


if __name__ == "__main__":
    unittest.main()
