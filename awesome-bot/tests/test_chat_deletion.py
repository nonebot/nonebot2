"""Check administrator scoping and retryable cleanup failures."""

import importlib
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

PACKAGE = "_chat_deletion_subject"
package = ModuleType(PACKAGE)
package.__path__ = [
    str(Path(__file__).resolve().parents[1] / "awesome_bot/plugins/ai_agent")
]


@asynccontextmanager
async def memory_lock(_bot: int, _peer: int) -> AsyncIterator[None]:
    yield


class Scope:
    def __init__(self, self_id: str, conversation_id: int, message_type: str) -> None:
        self.self_id = self_id
        self.conversation_id = conversation_id
        self.message_type = message_type


def stub(name: str, **exports: object) -> ModuleType:
    module = ModuleType(name)
    vars(module).update(exports)
    return module


modules = {
    PACKAGE: package,
    f"{PACKAGE}.life.life_sleep": stub(
        f"{PACKAGE}.life.life_sleep", clear_sleep_messages=Mock()
    ),
    f"{PACKAGE}.memory.long_term": stub(
        f"{PACKAGE}.memory.long_term", hold_private_memory=memory_lock
    ),
    f"{PACKAGE}.memory.persona_memory": stub(
        f"{PACKAGE}.memory.persona_memory", is_admin_private=Mock(return_value=True)
    ),
}
storage_root = "awesome_bot.plugins.db_storage"
for parent in (
    storage_root,
    f"{storage_root}.chroma",
    f"{storage_root}.mysql",
    f"{storage_root}.redis",
):
    modules[parent] = stub(parent, __path__=[])
modules[f"{storage_root}.chroma.connection"] = stub(
    f"{storage_root}.chroma.connection",
    config=SimpleNamespace(chroma_enabled=True),
)
modules[f"{storage_root}.chroma.memories"] = stub(
    f"{storage_root}.chroma.memories", delete_message_index=AsyncMock()
)
modules[f"{storage_root}.mysql.purge"] = stub(
    f"{storage_root}.mysql.purge", purge_conversation=AsyncMock(return_value=(88, 4))
)
modules[f"{storage_root}.redis.messages"] = stub(
    f"{storage_root}.redis.messages", clear_recent_messages=AsyncMock()
)
modules[f"{storage_root}.schemas"] = stub(
    f"{storage_root}.schemas", ConversationScope=Scope
)
with patch.dict(sys.modules, modules), patch("nonebot.require"):
    deletion = importlib.import_module(f"{PACKAGE}.chat_deletion")


class ChatDeletionTests(IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.event = SimpleNamespace(self_id=1001, user_id=42)
        self.locks = {}
        deletion.purge_conversation.reset_mock()
        deletion.purge_conversation.return_value = (88, 4)
        deletion.delete_message_index.reset_mock()
        deletion.delete_message_index.side_effect = None
        deletion.clear_recent_messages.reset_mock()
        deletion.clear_recent_messages.side_effect = None
        deletion.is_admin_private.return_value = True

    def test_target_requires_exact_kind_and_numeric_id(self) -> None:
        self.assertEqual(deletion.parse_target("群 2001"), ("group", "2001"))
        self.assertEqual(deletion.parse_target("私聊 3001"), ("private", "3001"))
        for arguments in ("", "2001", "群 all", "私聊 0", "群 2 extra"):
            self.assertIsNone(deletion.parse_target(arguments))

    async def test_only_admin_can_purge_and_scope_is_exact(self) -> None:
        deletion.is_admin_private.return_value = False
        await deletion.delete_chat(self.event, "群 2001", self.locks)
        deletion.purge_conversation.assert_not_awaited()

        deletion.is_admin_private.return_value = True
        reply = await deletion.delete_chat(self.event, "群 2001", self.locks)
        deletion.purge_conversation.assert_awaited_once_with("1001", "group", "2001")
        scope = deletion.delete_message_index.await_args.args[0]
        self.assertEqual(
            (scope.self_id, scope.conversation_id, scope.message_type),
            ("1001", 88, "group"),
        )
        deletion.clear_recent_messages.assert_awaited_once_with("1001", "group", "2001")
        self.assertIn("4", reply)

    async def test_failed_index_cleanup_is_reported_for_retry(self) -> None:
        deletion.delete_message_index.side_effect = RuntimeError("index down")
        reply = await deletion.delete_chat(self.event, "私聊 3001", self.locks)
        self.assertIn("重试", reply)
        self.assertIn("向量索引", reply)
        deletion.clear_recent_messages.assert_awaited_once_with(
            "1001", "private", "3001"
        )
