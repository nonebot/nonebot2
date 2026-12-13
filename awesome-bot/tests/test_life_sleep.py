"""A persona day stays consistent and sleeping replies wait for wake time."""

import importlib
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import ModuleType, SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

from nonebot.adapters.onebot.v11 import (
    Bot,
    GroupMessageEvent,
    Message,
    PrivateMessageEvent,
)

PACKAGE = "_xiaoli_sleep_test"
package = ModuleType(PACKAGE)
package.__path__ = [
    str(Path(__file__).resolve().parents[1] / "awesome_bot/plugins/ai_agent")
]
sys.modules[PACKAGE] = package
with patch("nonebot.get_plugin_config", side_effect=lambda model: model()):
    routine = importlib.import_module(f"{PACKAGE}.life.life_routine")
    clock = importlib.import_module(f"{PACKAGE}.life.life_time")
    sleep = importlib.import_module(f"{PACKAGE}.life.life_sleep")

BEIJING = timezone(timedelta(hours=8))


class LifeSleepTests(IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        database = patch.object(
            sleep, "_DATABASE", Path(directory.name) / "pending.sqlite3"
        )
        database.start()
        self.addCleanup(database.stop)

    def test_sleep_varies_by_day_and_superuser_stays_available(self) -> None:
        now = datetime(2026, 12, 10, 2, tzinfo=BEIJING)
        today = routine.sleep_window("1001", now.date(), BEIJING)
        self.assertEqual(today, routine.sleep_window("1001", now.date(), BEIJING))
        self.assertEqual(routine.sleeping_until("1001", now), today.end)
        starts = {
            routine.sleep_window(
                "1001", now.date() + timedelta(days=day), BEIJING
            ).start.time()
            for day in range(12)
        }
        self.assertGreater(len(starts), 1)
        ordinary = PrivateMessageEvent.model_construct(self_id=1001, user_id=55)
        admin = PrivateMessageEvent.model_construct(self_id=1001, user_id=42)
        driver = SimpleNamespace(config=SimpleNamespace(superusers={"42"}))
        with patch.object(sleep, "get_driver", return_value=driver):
            self.assertEqual(sleep.sleeping_for(ordinary, now), today.end)
            self.assertIsNone(sleep.sleeping_for(admin, now))
        with patch.object(routine.schedule_config, "life_sleep_enabled", new=False):
            self.assertIsNone(routine.sleeping_until("1001", now))
            self.assertFalse(
                any(
                    period["activity"] == "睡觉"
                    for period in clock.life_time_snapshot("1001", now, trusted=False)[
                        "day_timeline"
                    ]
                )
            )

    def test_day_timeline_covers_every_minute_without_claiming_idle_activity(
        self,
    ) -> None:
        now = datetime(2026, 12, 10, 2, tzinfo=BEIJING)
        snapshot = clock.life_time_snapshot("1001", now, trusted=False)
        periods = snapshot["day_timeline"]
        self.assertEqual(periods[0]["starts_at"], "2026-12-10T00:00+08:00")
        self.assertEqual(periods[-1]["ends_at"], "2026-12-11T00:00+08:00")
        self.assertEqual(sum(period["duration_minutes"] for period in periods), 1440)
        self.assertTrue(any(period["activity"] == "睡觉" for period in periods))
        self.assertTrue(any(period["activity"] == "空闲时间" for period in periods))
        self.assertEqual(snapshot["current_activity"]["activity"], "睡觉")
        self.assertEqual(len(snapshot["meals"]), 3)

    def test_meal_centers_and_duration_are_configurable_and_vary_by_day(self) -> None:
        settings = routine.LifeScheduleConfig(
            life_breakfast_time="08:45",
            life_lunch_time="12:15",
            life_dinner_time="18:30",
            life_meal_window_minutes=20,
            life_meal_duration_minutes=30,
            life_meal_duration_variation_minutes=5,
        )
        now = datetime(2026, 12, 10, 12, tzinfo=BEIJING)
        with patch.object(routine, "schedule_config", settings):
            meals = routine.meals_for("1001", now)
            next_day = routine.meals_for("1001", now + timedelta(days=1))
        for meal, center in zip(meals, ("08:45", "12:15", "18:30")):
            hour, minute = map(int, center.split(":"))
            expected = now.replace(hour=hour, minute=minute)
            self.assertLessEqual(
                abs((meal.arrived - expected).total_seconds()), 20 * 60
            )
            self.assertGreaterEqual(
                (meal.finished - meal.arrived).total_seconds(), 25 * 60
            )
            self.assertLessEqual(
                (meal.finished - meal.arrived).total_seconds(), 35 * 60
            )
        self.assertNotEqual(
            [meal.arrived.time() for meal in meals],
            [meal.arrived.time() for meal in next_day],
        )

    async def test_sleep_message_is_delivered_once_after_waking(self) -> None:
        bedtime = datetime(2026, 12, 10, 2, tzinfo=BEIJING)
        wake = routine.sleeping_until("1001", bedtime)
        self.assertIsNotNone(wake)
        event = PrivateMessageEvent.model_construct(
            self_id=1001,
            user_id=55,
            message_id=900,
            message=Message("你在吗"),
            time=int(bedtime.timestamp()),
            sub_type="friend",
        )
        await sleep.remember_sleep_message(event, wake)
        bot = Bot(Mock(), "1001")
        send = AsyncMock()
        draft = AsyncMock(return_value="昨晚睡着了，现在看到啦")
        with (
            patch.object(sleep, "get_bots", return_value={"1001": bot}),
            patch.object(bot, "send_private_msg", send),
            patch.object(sleep, "draft_short_reply", draft),
        ):
            await sleep.deliver_wake_replies(None, "model", bedtime)
            send.assert_not_awaited()
            await sleep.deliver_wake_replies(None, "model", wake + timedelta(minutes=5))
            await sleep.deliver_wake_replies(None, "model", wake + timedelta(minutes=6))
        send.assert_awaited_once_with(user_id=55, message="昨晚睡着了，现在看到啦")
        self.assertEqual(sleep._ready(1001, wake + timedelta(minutes=6)), [])

    async def test_group_message_wakes_in_original_group(self) -> None:
        bedtime = datetime(2026, 12, 10, 2, tzinfo=BEIJING)
        wake = routine.sleeping_until("1001", bedtime)
        self.assertIsNotNone(wake)
        event = GroupMessageEvent.model_construct(
            self_id=1001,
            user_id=55,
            group_id=20,
            message_id=901,
            message=Message("小黎在吗"),
            time=int(bedtime.timestamp()),
        )
        await sleep.remember_sleep_message(event, wake)
        bot = Bot(Mock(), "1001")
        send = AsyncMock()
        with (
            patch.object(sleep, "get_bots", return_value={"1001": bot}),
            patch.object(bot, "send_group_msg", send),
            patch.object(
                sleep, "draft_short_reply", AsyncMock(return_value="睡着了，刚看到")
            ),
        ):
            await sleep.deliver_wake_replies(None, "model", wake + timedelta(minutes=5))
        send.assert_awaited_once()
        call = send.await_args
        assert call is not None
        self.assertEqual(call.kwargs["group_id"], 20)
        self.assertEqual(call.kwargs["message"][0].type, "at")
