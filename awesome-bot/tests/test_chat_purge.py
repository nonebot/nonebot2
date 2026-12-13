"""The purge removes raw rows but keeps stored memory content."""

import importlib
import sys
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path
from types import ModuleType
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

PACKAGE = "_chat_purge_subject"
package = ModuleType(PACKAGE)
package.__path__ = [
    str(Path(__file__).resolve().parents[1] / "awesome_bot/plugins/db_storage/mysql")
]


@asynccontextmanager
async def transaction() -> AsyncIterator[None]:
    yield


class FakePool:
    def __init__(self) -> None:
        self.fetch_one = AsyncMock(return_value={"id": 88})
        self.fetch_val = AsyncMock(return_value=4)
        self.execute = AsyncMock()

    def transaction(self) -> AbstractAsyncContextManager[None]:
        return transaction()


pool = FakePool()
connection = ModuleType(f"{PACKAGE}.connection")
connection.__dict__["mysql_pool"] = pool
with patch.dict(sys.modules, {PACKAGE: package, connection.__name__: connection}):
    purge = importlib.import_module(f"{PACKAGE}.purge")


class ChatPurgeTests(IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        pool.fetch_one.reset_mock()
        pool.fetch_one.return_value = {"id": 88}
        pool.fetch_val.reset_mock()
        pool.execute.reset_mock()

    async def test_private_chat_deletes_raw_rows_but_keeps_memories(self) -> None:
        result = await purge.purge_conversation("1001", "private", "2001")
        self.assertEqual(result, (88, 4))
        fetch_call = pool.fetch_one.await_args
        assert fetch_call is not None
        query = fetch_call.args[0]
        self.assertIn("self_id=:self_id", query)
        self.assertIn("user_id=:target_id", query)
        self.assertEqual(fetch_call.kwargs["values"]["target_id"], "2001")

        statements = [call.args[0] for call in pool.execute.await_args_list]
        self.assertTrue(
            any("DELETE FROM private_messages" in sql for sql in statements)
        )
        self.assertTrue(any("DELETE FROM memory_sources" in sql for sql in statements))
        self.assertTrue(
            any(
                "DELETE FROM attachments" in sql or "DELETE a FROM attachments" in sql
                for sql in statements
            )
        )
        self.assertFalse(any("DELETE FROM memories " in sql for sql in statements))
        self.assertFalse(
            any("DELETE FROM profile_observations " in sql for sql in statements)
        )
        self.assertFalse(any("DELETE FROM user_profiles " in sql for sql in statements))
        self.assertTrue(
            any("UPDATE conversation_summaries" in sql for sql in statements)
        )

    async def test_missing_group_does_not_delete_anything(self) -> None:
        pool.fetch_one.return_value = None
        result = await purge.purge_conversation("1001", "group", "3001")
        self.assertIsNone(result)
        fetch_call = pool.fetch_one.await_args
        assert fetch_call is not None
        self.assertIn("group_id=:target_id", fetch_call.args[0])
        pool.execute.assert_not_awaited()
