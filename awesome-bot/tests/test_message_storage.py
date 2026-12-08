"""收发与上下文回归测试：隔离数据库和 QQ，不发送真实消息。"""

import importlib
import json
import sys
import types
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from nonebot.adapters.onebot.v11 import (
    Bot,
    Event,
    GroupMessageEvent,
    Message,
    PrivateMessageEvent,
)

ROOT = Path(__file__).resolve().parents[1] / "awesome_bot/plugins"


def package(name, path):
    module = types.ModuleType(name)
    module.__path__ = [str(path)]
    sys.modules[name] = module
    return module


package("_message_subject", ROOT / "db_storage")
package("_message_subject.mysql", ROOT / "db_storage/mysql")
package("_message_subject.chroma", ROOT / "db_storage/chroma")
connection = types.ModuleType("_message_subject.mysql.connection")
connection.mysql_pool = Mock()
sys.modules[connection.__name__] = connection
vector_module = types.ModuleType("_message_subject.chroma.messages")
vector_module.upsert_message = AsyncMock(return_value=True)
sys.modules[vector_module.__name__] = vector_module
cache_module = types.ModuleType("_message_subject.redis.messages")
cache_module.update_recent_messages = AsyncMock()
sys.modules[cache_module.__name__] = cache_module
with (
    patch("nonebot.message.event_preprocessor", side_effect=lambda fn: fn),
    patch.object(Bot, "on_called_api", side_effect=lambda fn: fn),
):
    messages = importlib.import_module("_message_subject.mysql.messages")
    queries = importlib.import_module("_message_subject.mysql.queries")
package("_memory_subject", ROOT / "ai_agent")
storage = types.SimpleNamespace(
    api=types.SimpleNamespace(get_recent_messages=AsyncMock())
)
with patch("nonebot.require", return_value=storage):
    memory = importlib.import_module("_memory_subject.memory")


def event(kind="private", sender=111, group=555, message_id=12):
    data = dict(
        time=1700000000,
        self_id=999,
        post_type="message",
        sub_type="friend" if kind == "private" else "normal",
        user_id=sender,
        message_type=kind,
        message_id=message_id,
        message=Message("你好"),
        raw_message="你好",
        font=0,
        sender={"user_id": sender, "nickname": "小明"},
    )
    return (
        PrivateMessageEvent(**data)
        if kind == "private"
        else GroupMessageEvent(**data, group_id=group)
    )


@asynccontextmanager
async def transaction():
    yield


class MessageTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.pool = Mock(
            transaction=transaction,
            execute=AsyncMock(),
            fetch_val=AsyncMock(return_value=77),
            fetch_all=AsyncMock(return_value=[]),
        )
        self.conversation = AsyncMock(return_value=10)
        self.index = AsyncMock(return_value=True)
        self.cache_update = AsyncMock()
        self.patches = [
            patch.object(messages, "mysql_pool", self.pool),
            patch.object(queries, "mysql_pool", self.pool),
            patch.object(messages, "get_or_create_conversation", self.conversation),
            patch.object(messages, "upsert_message", self.index),
            patch.object(messages, "update_recent_messages", self.cache_update),
        ]
        for p in self.patches:
            p.start()
        self.bot = Mock(spec=Bot)
        self.bot.self_id = "999"
        self.bot.get_msg = AsyncMock(
            return_value={
                "time": 1700000001,
                "message": "收到",
                "sender": {"user_id": 999, "nickname": "机器人"},
            }
        )
        storage.api.get_recent_messages.reset_mock()

    async def asyncTearDown(self):
        for p in reversed(self.patches):
            p.stop()

    def saved(self):
        return self.pool.execute.call_args.kwargs["values"]

    async def test_private_both_senders_keep_same_peer(self):
        await messages.handle_message(event())
        self.assertEqual(
            (
                self.saved()["peer_id"],
                self.saved()["user_id"],
                self.saved()["direction"],
            ),
            ("111", "111", "incoming"),
        )
        await messages.handle_sent_message(
            self.bot,
            None,
            "send_private_msg",
            {"user_id": 111, "message": "收到"},
            {"message_id": 13},
        )
        self.assertEqual(
            (
                self.saved()["peer_id"],
                self.saved()["user_id"],
                self.saved()["direction"],
            ),
            ("111", "999", "outgoing"),
        )
        self.assertEqual(
            self.conversation.await_args_list[0], self.conversation.await_args_list[1]
        )
        self.assertEqual(self.index.await_count, 2)
        self.assertEqual(self.cache_update.await_count, 2)
        self.assertTrue(
            all(
                call.args[1:] == ("111", 77)
                for call in self.cache_update.await_args_list
            )
        )
        self.assertEqual(self.saved()["time"], 1700000001)

    async def test_group_members_and_bot_share_conversation(self):
        await messages.handle_message(event("group", sender=111))
        await messages.handle_message(event("group", sender=222, message_id=14))
        await messages.handle_sent_message(
            self.bot,
            None,
            "send_msg",
            {"message_type": "group", "group_id": 555, "message": "收到"},
            {"message_id": 15},
        )
        self.assertEqual(len(set(str(c) for c in self.conversation.await_args_list)), 1)
        self.assertEqual(
            [c.kwargs["values"]["user_id"] for c in self.pool.execute.call_args_list],
            ["111", "222", "999"],
        )
        self.assertTrue(
            all(
                c.kwargs["values"]["group_id"] == "555"
                for c in self.pool.execute.call_args_list
            )
        )
        self.assertEqual(self.cache_update.await_count, 3)
        self.assertTrue(
            all(
                call.args[1:] == ("555", 77)
                for call in self.cache_update.await_args_list
            )
        )

    async def test_preserves_original_at_reply_and_full_sender(self):
        incoming = event("group")
        incoming.original_message = Message("[CQ:reply,id=8][CQ:at,qq=999]你好")
        await messages.handle_message(incoming)
        values = self.saved()
        self.assertEqual(values["reply_to_message_id"], 8)
        self.assertEqual(
            [s["type"] for s in json.loads(values["message"])], ["reply", "at", "text"]
        )
        self.assertEqual(json.loads(values["sender"])["nickname"], "小明")
        self.assertEqual(
            json.loads(values["raw_event"])["message"], json.loads(values["message"])
        )

    async def test_sent_private_event_uses_target_not_self(self):
        sent = Event(
            time=1700000000,
            self_id=999,
            post_type="message_sent",
            message_type="private",
            user_id=999,
            target_id=111,
            message_id=13,
            message=[{"type": "text", "data": {"text": "收到"}}],
        )
        await messages.handle_message(sent)
        self.assertEqual(self.saved()["peer_id"], "111")
        self.assertEqual(self.saved()["direction"], "outgoing")

    async def test_failed_send_and_other_api_and_notice_are_ignored(self):
        await messages.handle_sent_message(
            self.bot, RuntimeError("失败"), "send_msg", {}, None
        )
        await messages.handle_sent_message(self.bot, None, "get_msg", {}, {})
        await messages.handle_message(Event(time=1, self_id=999, post_type="notice"))
        self.pool.execute.assert_not_awaited()
        self.bot.get_msg.assert_not_awaited()

    async def test_detail_failure_keeps_auto_escape_and_temporary_private_target(self):
        self.bot.get_msg.side_effect = RuntimeError("获取失败")
        await messages.handle_sent_message(
            self.bot,
            None,
            "send_msg",
            {
                "message_type": "private",
                "user_id": 111,
                "group_id": 555,
                "message": "[CQ:at,qq=2]",
                "auto_escape": True,
            },
            {"message_id": 16},
        )
        self.assertEqual(self.saved()["peer_id"], "111")
        self.assertNotIn("group_id", self.saved())
        self.assertEqual(
            json.loads(self.saved()["message"]),
            [{"type": "text", "data": {"text": "[CQ:at,qq=2]"}}],
        )
        self.assertIsNone(self.saved()["raw_event"])

    async def test_vector_failure_does_not_undo_sql(self):
        self.index.side_effect = RuntimeError("索引离线")
        await messages.handle_message(event())
        self.pool.execute.assert_awaited_once()
        self.pool.fetch_val.assert_awaited_once()
        self.cache_update.assert_awaited_once()

    async def test_voice_send_fallback_keeps_segment_without_inline_audio(self):
        self.bot.get_msg.side_effect = RuntimeError("获取失败")
        outgoing = Message("[CQ:record,file=base64://YXVkaW8=]")
        await messages.handle_sent_message(
            self.bot,
            None,
            "send_private_msg",
            {"user_id": 111, "message": outgoing},
            {"message_id": 17},
        )
        self.assertEqual(
            json.loads(self.saved()["message"]), [{"type": "record", "data": {}}]
        )
        self.assertEqual(outgoing[0].data["file"], "base64://YXVkaW8=")

    async def test_sql_failure_does_not_update_cache_or_vector(self):
        self.pool.execute.side_effect = RuntimeError("SQL unavailable")
        await messages.handle_message(event())
        self.cache_update.assert_not_awaited()
        self.index.assert_not_awaited()

    async def test_queries_select_whole_group_and_private_peer(self):
        self.pool.fetch_all.return_value = [{"id": 2}, {"id": 1}]
        for kind, target_column in [("private", "peer_id"), ("group", "group_id")]:
            rows = await queries.get_recent_messages("999", kind, "555", 12)
            call = self.pool.fetch_all.call_args.kwargs
            self.assertIn(f"{target_column} = :target_id", call["query"])
            self.assertIn("self_id = :self_id", call["query"])
            self.assertNotIn("user_id =", call["query"])
            self.assertIn("message_id <> :current_message_id", call["query"])
            self.assertEqual(rows, [{"id": 1}, {"id": 2}])

    async def test_history_contains_members_and_bot_in_order(self):
        storage.api.get_recent_messages.return_value = [
            dict(
                user_id=str(uid),
                sender={"nickname": name},
                time=1700000000 + i,
                text_content=text,
                message=[],
                direction=direction,
            )
            for i, (uid, name, text, direction) in enumerate(
                [
                    (111, "小明", "去爬山吗", "incoming"),
                    (222, "小红", "好啊", "incoming"),
                    (999, "机器人", "周末见", "outgoing"),
                ]
            )
        ]
        first = await memory.load_history(event("group", sender=111), 30, 12000)
        second = await memory.load_history(event("group", sender=222), 30, 12000)
        self.assertEqual(first, second)
        self.assertEqual(
            [item["role"] for item in first], ["user", "user", "assistant"]
        )
        self.assertIn("小明（QQ：111）", first[0]["content"])
        self.assertIn("小红（QQ：222）", first[1]["content"])
        self.assertEqual(first[2]["content"], "周末见")
        self.assertEqual(
            storage.api.get_recent_messages.await_args_list[0],
            storage.api.get_recent_messages.await_args_list[1],
        )
        await memory.load_history(event(), 30, 12000)
        self.assertEqual(
            storage.api.get_recent_messages.call_args.kwargs["target_id"], "111"
        )

    async def test_context_budget_does_not_modify_saved_content(self):
        row = dict(
            user_id="999",
            sender={},
            time=1,
            text_content="字" * 200,
            message=[],
            direction="outgoing",
        )
        storage.api.get_recent_messages.return_value = [row]
        history = await memory.load_history(event(), 30, 50)
        self.assertLessEqual(len(history[0]["content"]), 50)
        self.assertEqual(len(row["text_content"]), 200)

    async def test_group_history_preserves_explicit_recipients_and_reply_links(self):
        storage.api.get_recent_messages.return_value = [
            dict(
                user_id="111",
                sender={"nickname": "小明"},
                time=1,
                message_id=71,
                text_content="你怎么看",
                direction="incoming",
                message=[{"type": "at", "data": {"qq": "222"}}],
                reply_to_message_id=None,
            ),
            dict(
                user_id="333",
                sender={"nickname": "小红"},
                time=2,
                message_id=72,
                text_content="我觉得可以",
                direction="incoming",
                message=[],
                reply_to_message_id=71,
            ),
        ]
        history = await memory.load_history(event("group", sender=111), 30, 1_000)

        self.assertIn('"@对象QQ": ["222"]', history[0]["content"])
        self.assertIn('"消息ID": 71', history[0]["content"])
        self.assertIn('"引用消息ID": 71', history[1]["content"])


if __name__ == "__main__":
    unittest.main()
