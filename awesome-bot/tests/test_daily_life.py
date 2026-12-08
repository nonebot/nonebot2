"""Daily life is produced from persona memory without a QQ message event."""

import importlib
import json
import sys
from datetime import datetime, timezone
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
            return {
                "memories": [
                    entry
                    for entry in stores
                    if entry["request_id"] == payload.get("request_id")
                ]
            }

        morning = datetime(2026, 12, 7, 9, tzinfo=daily_life.BEIJING_TIME)
        with patch.object(daily_life, "request_life", side_effect=request):
            await daily_life.advance_life("1001", morning, client, "test-model")
            await daily_life.advance_life("1001", morning, client, "test-model")

        create.assert_awaited_once()
        reference = json.loads(create.await_args.kwargs["messages"][1]["content"])
        self.assertEqual(reference, {"今天的角色记录": [], "近期的角色记录": []})
        self.assertEqual(
            stores,
            [
                {
                    **plan,
                    "on_date": "2026-12-07",
                    "request_id": "daily-life-2026-12-07-plan",
                }
            ],
        )

    async def test_daytime_stages_use_earlier_records_and_keep_one_entry_each(
        self,
    ) -> None:
        morning_plan = {"title": "学两道菜", "state": "planned"}
        progress = {
            "title": "挑了个菜谱",
            "content": "午休看好菜谱，等下班再试。",
            "topics": ["日常"],
            "state": "planned",
        }
        evening = {
            "title": "试做番茄炒蛋",
            "content": "晚饭试做了一盘番茄炒蛋。",
            "topics": ["日常"],
            "state": "done",
        }
        stores = [{**morning_plan, "request_id": "daily-life-2026-12-07-plan"}]
        create = AsyncMock(
            side_effect=[
                SimpleNamespace(
                    choices=[
                        SimpleNamespace(
                            message=SimpleNamespace(content=json.dumps(entry))
                        )
                    ]
                )
                for entry in (progress, evening)
            ]
        )
        client = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=create)),
        )
        client.with_options = lambda **_options: client

        async def request(_persona: str, suffix: str, payload: dict) -> dict:
            if suffix == "":
                stores.append(payload)
                return {"memory": payload}
            if key := payload.get("request_id"):
                return {
                    "memories": [
                        entry for entry in stores if entry["request_id"] == key
                    ]
                }
            return {"memories": stores}

        with patch.object(daily_life, "request_life", side_effect=request):
            # 05:00 UTC 和 12:00 UTC 分别为北京时间 13:00 与 20:00。
            for hour in (0, 5, 6, 12, 13):
                now = datetime(2026, 12, 7, hour, tzinfo=timezone.utc)
                await daily_life.advance_life("1001", now, client, "test-model")

        self.assertEqual(create.await_count, 2)
        self.assertEqual(
            [entry["request_id"] for entry in stores],
            [
                "daily-life-2026-12-07-plan",
                "daily-life-2026-12-07-progress",
                "daily-life-2026-12-07",
            ],
        )
        initial = json.loads(create.await_args_list[0].kwargs["messages"][1]["content"])
        latest = json.loads(create.await_args_list[1].kwargs["messages"][1]["content"])
        self.assertEqual(initial["今天的角色记录"][0]["title"], morning_plan["title"])
        self.assertEqual(latest["今天的角色记录"][1]["title"], progress["title"])
        self.assertEqual(stores[-1]["state"], "done")
