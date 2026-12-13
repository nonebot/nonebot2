"""Self statements are archived as claims until a role event is verified."""

import importlib
import json
import sys
from datetime import date
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Literal
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

PACKAGE = "_self_memory_test"
package = ModuleType(PACKAGE)
package.__path__ = [
    str(Path(__file__).resolve().parents[1] / "awesome_bot/plugins/ai_agent")
]
sys.modules[PACKAGE] = package
stubs = {}
for name in (
    "awesome_bot.plugins.db_storage",
    "awesome_bot.plugins.db_storage.mysql",
    "awesome_bot.plugins.db_storage.redis",
):
    module = ModuleType(name)
    module.__path__ = []
    stubs[name] = module
database = ModuleType("awesome_bot.plugins.db_storage.mysql.long_term_memory")
database.MemoryType = Literal["fact", "preference", "event", "other"]
stubs[database.__name__] = database
cache = ModuleType("awesome_bot.plugins.db_storage.redis.messages")
cache.invalidate_recent_messages = AsyncMock()
stubs[cache.__name__] = cache
schemas = ModuleType("awesome_bot.plugins.db_storage.schemas")
schemas.ConversationScope = SimpleNamespace
stubs[schemas.__name__] = schemas
matcher = Mock()
matcher.handle.return_value = lambda handler: handler
driver = SimpleNamespace(
    config=SimpleNamespace(superusers={"551"}),
    on_shutdown=lambda handler: handler,
)
with (
    patch.dict(sys.modules, stubs),
    patch("nonebot.require", return_value=SimpleNamespace()),
    patch("nonebot.get_driver", return_value=driver),
    patch("nonebot.get_plugin_config", side_effect=lambda model: model()),
    patch("nonebot.on_message", return_value=matcher),
    patch("nonebot.on_notice", return_value=matcher),
):
    memory = importlib.import_module(f"{PACKAGE}.memory.long_term")


class SelfMemoryTests(IsolatedAsyncioTestCase):
    def test_model_output_accepts_a_dated_self_event(self) -> None:
        extraction = memory.Extraction.model_validate_json(
            json.dumps(
                {
                    "memories": [],
                    "self_events": [
                        {
                            "source_id": 42,
                            "kind": "meal",
                            "on_date": "2026-12-08",
                            "summary": "午饭吃了面",
                        }
                    ],
                }
            )
        )
        self.assertEqual(extraction.self_events[0].on_date, date(2026, 12, 8))

    async def test_matching_meal_is_promoted_to_verified_routine_event(self) -> None:
        settings = SimpleNamespace(
            muse_api_token="token", xiaoli_trusted_qq_users={"551"}
        )
        client = SimpleNamespace(skill=AsyncMock())
        rows = [{"id": 42, "text_content": "今天午饭吃了面", "time": 1796731200}]
        drafts = [
            memory.SelfEventDraft(
                source_id=42,
                kind="meal",
                on_date=date(2026, 12, 8),
                summary="午饭吃了面",
            )
        ]
        with (
            patch.object(memory, "persona_config", settings),
            patch.object(memory, "life_client", return_value=client),
            patch.object(memory, "get_driver", return_value=driver),
            patch.object(
                memory, "sync_mentioned_meal", AsyncMock(return_value=True)
            ) as verify,
            patch.object(memory, "persist_life_event", AsyncMock()) as statement,
        ):
            await memory._save_self_events((1001, 551), rows, drafts)
        verify.assert_awaited_once()
        statement.assert_not_awaited()
        client.skill.assert_awaited_once_with("1001")

    async def test_unverified_speech_is_labelled_and_scoped(self) -> None:
        settings = SimpleNamespace(
            muse_api_token="token", xiaoli_trusted_qq_users={"551"}
        )
        client = SimpleNamespace(skill=AsyncMock())
        rows = [{"id": 42, "text_content": "我去逛书店了", "time": 1796731200}]
        drafts = [
            memory.SelfEventDraft(
                source_id=42,
                kind="other",
                on_date=date(2026, 12, 8),
                summary="去逛了书店",
            )
        ]
        with (
            patch.object(memory, "persona_config", settings),
            patch.object(memory, "life_client", return_value=client),
            patch.object(memory, "get_driver", return_value=driver),
            patch.object(memory, "persist_life_event", AsyncMock()) as write,
        ):
            await memory._save_self_events((1001, 551), rows, drafts)
            await memory._save_self_events((1001, 552), rows, drafts)
        write.assert_awaited_once()
        event = write.await_args.args[3]
        self.assertEqual(event.kind, "statement")
        self.assertEqual(event.visibility, "trusted")
        self.assertIn("尚未核验", event.content)
        self.assertEqual(event.actual_start, event.actual_end)
        client.skill.assert_awaited_once_with("1001")

    async def test_claim_is_not_written_when_it_contains_a_secret(self) -> None:
        settings = SimpleNamespace(
            muse_api_token="token", xiaoli_trusted_qq_users={"551"}
        )
        rows = [{"id": 42, "text_content": "密码是 abc", "time": 1796731200}]
        drafts = [
            memory.SelfEventDraft(
                source_id=42,
                kind="other",
                on_date=date(2026, 12, 8),
                summary="去逛了书店",
            )
        ]
        with (
            patch.object(memory, "persona_config", settings),
            patch.object(memory, "get_driver", return_value=driver),
            patch.object(memory, "persist_life_event", AsyncMock()) as write,
        ):
            await memory._save_self_events((1001, 551), rows, drafts)
        write.assert_not_awaited()
