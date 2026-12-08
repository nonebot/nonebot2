"""聊天记录向量检索的回归测试。"""

import importlib
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

ROOT = Path(__file__).resolve().parents[1] / "awesome_bot/plugins/db_storage"
PACKAGE = "_chat_retrieval_subject"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(ROOT)]
sys.modules[PACKAGE] = package
config = types.SimpleNamespace(rag_top_k=10, rag_recent_message_limit=200)


def stub(name, **attributes):
    module = types.ModuleType(f"{PACKAGE}.{name}")
    module.__dict__.update(attributes)
    sys.modules[module.__name__] = module
    return module


stub("chroma.connection", run=AsyncMock())
stub("chroma.embeddings", encode=Mock())
stub("mysql.connection", mysql_pool=Mock())
stub("redis.messages", get_recent_messages=AsyncMock())
with patch("nonebot.get_plugin_config", return_value=config):
    api = importlib.import_module(f"{PACKAGE}.api")
    vectors = importlib.import_module(f"{PACKAGE}.chroma.messages")
Scope = importlib.import_module(f"{PACKAGE}.schemas").ConversationScope


def hit(identifier, content=None):
    return dict(
        id=identifier,
        message_id=-1000 - identifier,
        user_id=str(identifier),
        text_content=content or f"消息{identifier}",
        time=identifier,
        direction="incoming",
    )


def candidates(identifiers):
    return dict(
        ids=[[f"message:999:group:10:{i}" for i in identifiers]],
        metadatas=[
            [dict(record_type="message", message_record_id=str(i)) for i in identifiers]
        ],
        documents=[[f"消息{i}" for i in identifiers]],
        distances=[[i / 100 for i in range(len(identifiers))]],
    )


class RetrievalTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.scope = Scope(self_id="999", message_type="group", conversation_id=10)
        self.search = AsyncMock(return_value=candidates([1, 2, 3]))
        self.sql = AsyncMock(
            side_effect=lambda *, scope, message_record_id: hit(message_record_id)
        )
        self.record_ids = list(range(1, 201))
        self.recent_ids = AsyncMock(return_value=self.record_ids)
        self.patches = [
            patch.object(api, "search_messages", self.search),
            patch.object(api, "get_message_by_id_mysql", self.sql),
            patch.object(api, "get_recent_message_ids", self.recent_ids),
        ]
        for item in self.patches:
            item.start()

    async def asyncTearDown(self):
        for item in reversed(self.patches):
            item.stop()

    async def test_passes_top_k_to_chroma_and_preserves_vector_order(self):
        result = await api.search_chat_messages(self.scope, "问题", top_k=2)
        self.search.assert_awaited_once_with(
            scope=self.scope,
            query="问题",
            top_k=2,
            message_record_ids=self.record_ids,
        )
        self.assertEqual([row["message_record_id"] for row in result], [1, 2])
        self.assertEqual(result[0]["retrieval_rank"], 1)
        self.assertEqual(result[1]["vector_distance"], 0.01)
        self.assertEqual(result[0]["vector_id"], "message:999:group:10:1")
        self.assertEqual(result[0]["source_table"], "group_messages")
        self.assertEqual(result[0]["self_id"], "999")
        self.assertEqual(result[0]["conversation_id"], 10)
        self.assertEqual(result[0]["message_type"], "group")
        self.assertEqual(result[0]["message_id"], -1001)
        self.assertEqual(len({item["trace_id"] for item in result}), 1)
        self.assertTrue(
            all(call.kwargs["scope"] == self.scope for call in self.sql.await_args_list)
        )

    async def test_default_returns_ten(self):
        self.search.return_value = candidates(range(1, 16))
        result = await api.search_chat_messages(self.scope, "问题")
        self.search.assert_awaited_once_with(
            scope=self.scope,
            query="问题",
            top_k=10,
            message_record_ids=self.record_ids,
        )
        self.assertEqual(self.sql.await_count, 10)
        self.assertEqual(
            [row["message_record_id"] for row in result], list(range(1, 11))
        )

    async def test_missing_stale_and_duplicate_records_are_filtered(self):
        self.search.return_value = candidates([1, 2, 2, 3, 4])
        rows = {1: None, 2: hit(2), 3: hit(3, "已修改的正文"), 4: hit(4, " 消息4 ")}
        self.sql.side_effect = lambda *, scope, message_record_id: rows[
            message_record_id
        ]
        result = await api.search_chat_messages(self.scope, "问题")
        self.assertEqual([row["message_record_id"] for row in result], [2, 4])
        self.assertEqual(self.sql.await_count, 4)
        self.assertEqual(result[1]["content"], " 消息4 ")

    async def test_private_source_uses_private_table(self):
        scope = Scope(self_id="888", message_type="private", conversation_id=20)
        self.search.return_value = candidates([1])
        self.search.return_value["ids"] = [["message:888:private:20:1"]]
        result = await api.search_chat_messages(scope, "问题")
        self.assertEqual(result[0]["source_table"], "private_messages")
        self.assertEqual(result[0]["self_id"], "888")
        self.assertEqual(result[0]["conversation_id"], 20)
        self.assertEqual(result[0]["message_type"], "private")
        self.assertEqual(result[0]["vector_id"], "message:888:private:20:1")

    async def test_trace_covers_recall_filters_and_final_order(self):
        self.search.return_value = candidates([1, 2, 2, 3, 4, 5])
        rows = {1: None, 2: hit(2), 3: hit(3, "修改过的正文"), 4: hit(4), 5: hit(5)}
        rows[4]["text_content"] = ""
        self.sql.side_effect = lambda *, scope, message_record_id: rows[
            message_record_id
        ]
        with patch.object(api, "logger") as log:
            result = await api.search_chat_messages(self.scope, "查询内容")
        trace_id = result[0]["trace_id"]
        calls = log.debug.call_args_list + log.info.call_args_list
        self.assertTrue(all(call.args[1] == trace_id for call in calls))
        rendered = [call.args[0].format(*call.args[1:]) for call in calls]
        self.assertTrue(
            any(
                "向量召回" in line and "message:999:group:10:1" in line
                for line in rendered
            )
        )
        for reason in [
            "可能已删除或撤回",
            "过滤重复记录",
            "正文与 MySQL 不一致",
            "原文没有文字",
        ]:
            self.assertTrue(any(reason in line for line in rendered))
        finals = [line for line in rendered if "最终第" in line]
        self.assertEqual(len(finals), 2)
        self.assertIn("record_id=2", finals[0])
        self.assertIn("record_id=5", finals[1])
        self.assertIn("qq_message_id=-1005", finals[1])
        self.assertTrue(any("召回 6 条，返回 2 条" in line for line in rendered))
        with patch.object(api, "logger"):
            another = await api.search_chat_messages(self.scope, "查询内容")
        self.assertNotEqual(trace_id, another[0]["trace_id"])

    async def test_empty_candidates_skip_sql(self):
        self.search.return_value = candidates([])
        self.assertEqual(await api.search_chat_messages(self.scope, "问题"), [])
        self.sql.assert_not_awaited()

    async def test_search_window_is_scoped_and_ignores_candidates_outside_it(self):
        self.recent_ids.return_value = [2]
        self.search.return_value = candidates([201, 2])
        result = await api.search_chat_messages(
            self.scope, "问题", exclude_message_id=-1001
        )
        self.recent_ids.assert_awaited_once_with(
            self.scope, 200, exclude_message_id=-1001
        )
        self.search.assert_awaited_once_with(
            scope=self.scope,
            query="问题",
            top_k=10,
            message_record_ids=[2],
        )
        self.assertEqual([row["message_record_id"] for row in result], [2])
        self.sql.assert_awaited_once_with(scope=self.scope, message_record_id=2)

    async def test_empty_recent_window_skips_chroma(self):
        self.recent_ids.return_value = []
        self.assertEqual(await api.search_chat_messages(self.scope, "问题"), [])
        self.search.assert_not_awaited()

    async def test_invalid_top_k_skips_chroma(self):
        for size in [0, 21, True]:
            with self.assertRaises(ValueError):
                await api.search_chat_messages(self.scope, "问题", top_k=size)
        self.search.assert_not_awaited()

    async def test_caps_larger_configured_and_explicit_top_k(self):
        with patch.object(config, "rag_top_k", 15):
            await api.search_chat_messages(self.scope, "问题")
        await api.search_chat_messages(self.scope, "问题", top_k=20)
        self.assertEqual(
            [call.kwargs["top_k"] for call in self.search.await_args_list], [10, 10]
        )


class VectorRecallTests(unittest.IsolatedAsyncioTestCase):
    async def test_filters_scope_and_queries_ten_candidates_by_default(self):
        collection = Mock(
            count=Mock(return_value=30), query=Mock(return_value=candidates([1]))
        )

        async def run(operation):
            return operation(collection)

        scope = Scope(self_id="999", message_type="private", conversation_id=7)
        ids = list(range(10, 21))
        with (
            patch.object(vectors, "run", run),
            patch.object(vectors, "encode", return_value=[[1, 0]]) as encode,
        ):
            await vectors.search_messages(scope, " 问题 ", message_record_ids=ids)
        encode.assert_called_once_with(["问题"], query=True)
        arguments = collection.query.call_args.kwargs
        self.assertEqual(arguments["n_results"], 10)
        self.assertEqual(arguments["ids"], [f"message:999:private:7:{i}" for i in ids])
        self.assertEqual(
            arguments["where"]["$and"],
            [
                {"record_type": "message"},
                {"self_id": "999"},
                {"message_type": "private"},
                {"conversation_id": "7"},
            ],
        )

    async def test_empty_collection_skips_embedding(self):
        collection = Mock(count=Mock(return_value=0))

        async def run(operation):
            return operation(collection)

        scope = Scope(self_id="999", message_type="group", conversation_id=7)
        with (
            patch.object(vectors, "run", run),
            patch.object(vectors, "encode") as encode,
        ):
            result = await vectors.search_messages(
                scope, "问题", message_record_ids=[1]
            )
        self.assertEqual(result["metadatas"], [[]])
        encode.assert_not_called()
        collection.query.assert_not_called()


if __name__ == "__main__":
    unittest.main()
