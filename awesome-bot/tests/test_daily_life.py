"""Daily life is produced from persona memory without a QQ message event."""

import importlib
import json
import sys
from datetime import date
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

PACKAGE = "_xiaoli_daily_life_test"
modules = ModuleType(PACKAGE)
modules.__path__ = [
    str(Path(__file__).resolve().parents[1] / "awesome_bot/plugins/ai_agent")
]
sys.modules[PACKAGE] = modules
with patch("nonebot.get_plugin_config", side_effect=lambda model: model()):
    daily_life = importlib.import_module(f"{PACKAGE}.daily_life")


class DailyLifeTests(IsolatedAsyncioTestCase):
    async def test_records_a_plan_without_chat_and_does_not_repeat(self) -> None:
        plan = {
            "title": "下次逛书店",
            "content": "想周末去挑一本小说。",
            "topics": ["日常"],
            "state": "planned",
        }
        message = SimpleNamespace(content=json.dumps(plan, ensure_ascii=False))
        response = SimpleNamespace(choices=[SimpleNamespace(message=message)])
        create = AsyncMock(return_value=response)
        client = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=create))
        )
        client.with_options = lambda **_options: client
        stores: list[dict] = []

        async def request(persona: str, suffix: str, payload: dict) -> dict:
            self.assertEqual(persona, "1001")
            if suffix == "":
                stores.append(payload)
                return {"memory": payload}
            return {"memories": stores if "request_id" in payload else []}

        day = date(2026, 12, 7)
        with patch.object(daily_life, "request_life", side_effect=request):
            await daily_life.advance_life("1001", day, client, "test-model")
            await daily_life.advance_life("1001", day, client, "test-model")

        create.assert_awaited_once()
        reference = json.loads(create.await_args.kwargs["messages"][1]["content"])
        self.assertEqual(reference, {"今天的角色记录": [], "近期的角色记录": []})
        self.assertEqual(
            stores,
            [
                {
                    **plan,
                    "on_date": "2026-12-07",
                    "request_id": "daily-life-2026-12-07",
                }
            ],
        )
