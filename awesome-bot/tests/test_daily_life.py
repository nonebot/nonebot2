"""Daily life is produced from persona memory without a QQ message event."""

import asyncio
import importlib
import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import ModuleType, SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

from nonebot.adapters.onebot.v11 import (
    GroupMessageEvent,
    Message,
    MessageSegment,
    PrivateMessageEvent,
)

PACKAGE = "_xiaoli_daily_life_test"
modules = ModuleType(PACKAGE)
modules.__path__ = [
    str(Path(__file__).resolve().parents[1] / "awesome_bot/plugins/ai_agent")
]
sys.modules[PACKAGE] = modules
with patch("nonebot.get_plugin_config", side_effect=lambda model: model()):
    daily_life = importlib.import_module(f"{PACKAGE}.daily_life")
    routine = importlib.import_module(f"{PACKAGE}.life_routine")
    appointments = importlib.import_module(f"{PACKAGE}.life_appointments")
    reading = importlib.import_module(f"{PACKAGE}.life_reading")
    project = importlib.import_module(f"{PACKAGE}.life_project")


class DailyLifeTests(IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        for module, name, filename in (
            (daily_life, "_STAGE_DATABASE", "checks.sqlite3"),
            (routine, "_PLANS", "plans.sqlite3"),
            (appointments, "_DATABASE", "appointments.sqlite3"),
            (project, "_PROJECT_DATA", "project"),
        ):
            database = patch.object(module, name, Path(directory.name) / filename)
            database.start()
            self.addCleanup(database.stop)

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
        morning_plan = {"title": "复核工具调用", "state": "planned"}
        progress = {
            "title": "记下工具参数问题",
            "content": "模拟请求里少了一个检索参数，需要补上校验。",
            "topics": ["工作"],
            "state": "done",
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

    async def test_a_skipped_stage_does_not_create_a_memory_or_retry(self) -> None:
        response = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="null"))]
        )
        create = AsyncMock(return_value=response)
        client = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=create)),
        )
        client.with_options = lambda **_options: client
        request = AsyncMock(return_value={"memories": []})
        now = datetime(2026, 12, 8, 17, 30, tzinfo=daily_life.BEIJING_TIME)

        work_check = AsyncMock(return_value="本地回归通过 4 项")
        with (
            patch.object(daily_life, "request_life", request),
            patch.object(daily_life, "run_work_check", work_check),
        ):
            await daily_life.advance_life("1001", now, client, "test-model")
            await daily_life.advance_life("1001", now, client, "test-model")

        create.assert_awaited_once()
        self.assertTrue(
            all(call.args[1] == "/search" for call in request.await_args_list)
        )
        self.assertEqual(
            request.await_args_list[0].args[2]["request_id"],
            "daily-life-2026-12-08-work-review",
        )
        self.assertIn("检索与记忆", create.await_args.kwargs["messages"][0]["content"])
        work_check.assert_awaited_once_with(1)

    def test_weekday_task_lunch_handoff_and_weekend_are_fixed(self) -> None:
        tuesday = datetime(2026, 12, 8, 9, tzinfo=daily_life.BEIJING_TIME)
        self.assertIn("多轮追问", daily_life.work_status(tuesday, include_tasks=True))
        self.assertIn(
            "午休", daily_life.work_status(tuesday.replace(hour=12), include_tasks=True)
        )
        self.assertIn(
            "整理检索与记忆",
            daily_life.work_status(
                tuesday.replace(hour=17, minute=30), include_tasks=True
            ),
        )
        self.assertIn(
            "下班", daily_life.work_status(tuesday.replace(hour=18), include_tasks=True)
        )
        saturday = tuesday.replace(day=12)
        self.assertIsNone(daily_life.weekday_focus(saturday))
        self.assertIn("休息日", daily_life.work_status(saturday, include_tasks=True))

    def test_meal_reaches_waiting_eating_and_finished_in_order(self) -> None:
        today = datetime(2026, 12, 8, tzinfo=daily_life.BEIJING_TIME)
        lunches = (routine.meals_for(str(bot), today)[0] for bot in range(50))
        lunch = next(
            meal for meal in lunches if meal.dish and meal.arrived > meal.expected
        )
        self.assertIn("外卖还在路上", lunch.status(lunch.expected))
        self.assertIn("正在吃", lunch.status(lunch.arrived))
        self.assertIn("吃完", lunch.status(lunch.finished))

    async def test_appointment_requires_a_confirmation_and_can_only_be_claimed_once(
        self,
    ) -> None:
        now = datetime(2026, 12, 8, 9, 50, tzinfo=daily_life.BEIJING_TIME)
        start = now.replace(hour=10, minute=0)
        end = start + timedelta(hours=2)
        with (
            patch.object(
                routine,
                "busy_focus_end",
                side_effect=lambda _, moment: end if start <= moment < end else None,
            ),
            patch.object(routine, "meals_for", return_value=()),
        ):
            first = await appointments.appointment_reply(1001, 551, "/约聊 10:00", now)
            self.assertIn("12:00", first)
            due = int(end.timestamp())
            self.assertEqual(appointments._due_appointments(1001, due), [])
            accepted = await appointments.appointment_reply(
                1001,
                551,
                "好",
                now + timedelta(minutes=1),
            )
        self.assertIn("我来找你", accepted)
        self.assertEqual(appointments._due_appointments(1001, due), [(551, due)])
        self.assertEqual(appointments._due_appointments(1002, due), [])
        self.assertTrue(appointments._claim_appointment(1001, 551, due, due))
        self.assertFalse(appointments._claim_appointment(1001, 551, due, due))
        self.assertEqual(appointments._due_appointments(1001, due), [])

    def test_weekly_focus_picks_three_days_with_one_block_each(self) -> None:
        monday = datetime(2026, 12, 7, tzinfo=daily_life.BEIJING_TIME)
        days = [monday + timedelta(days=day) for day in range(7)]
        starts = routine._weekly_focus_starts("1001", monday.date())
        self.assertEqual(len(starts), 3)
        self.assertNotEqual(
            starts,
            routine._weekly_focus_starts("1001", monday.date() + timedelta(days=7)),
        )
        for weekday, day in enumerate(days):
            with self.subTest(weekday=weekday):
                self.assertIsNone(routine.busy_focus_end("1001", day))
                if weekday in starts:
                    start = day + starts[weekday]
                    end = start + timedelta(hours=2)
                    before = start - timedelta(minutes=1)
                    self.assertIsNone(routine.busy_focus_end("1001", before))
                    self.assertEqual(routine.busy_focus_end("1001", start), end)
                    self.assertIsNone(routine.busy_focus_end("1001", end))

    async def test_concurrent_busy_messages_schedule_one_followup(self) -> None:
        now = datetime(2026, 12, 8, 10, tzinfo=daily_life.BEIJING_TIME)
        end = now + timedelta(hours=1)
        with patch.object(appointments, "busy_focus_end", return_value=end):
            replies = await asyncio.gather(
                appointments.appointment_reply(1001, 551, "在干嘛", now),
                appointments.appointment_reply(1001, 551, "有空吗", now),
            )
            self.assertCountEqual(
                replies,
                ["", "我手头有件事得忙完，今天11:00我来找你哈"],
            )
            acknowledged = await appointments.appointment_reply(1001, 551, "好", now)
            self.assertEqual(acknowledged, "")
        due = int(end.timestamp())
        self.assertEqual(appointments._due_appointments(1001, due - 1), [])
        self.assertEqual(appointments._due_appointments(1001, due), [(551, due)])

    async def test_light_activity_still_allows_private_conversation(self) -> None:
        now = datetime(2026, 12, 8, 12, tzinfo=daily_life.BEIJING_TIME)
        message = Message("我刚下班")
        admin = PrivateMessageEvent.model_construct(
            self_id=1001,
            user_id=551,
            sub_type="friend",
            message=message,
        )
        other = admin.model_copy(update={"user_id": 552})
        matcher = Mock(finish=AsyncMock())
        admin_state = {}
        other_state = {}
        with (
            patch.object(appointments.config, "muse_auto_life_enabled", new=True),
            patch.object(appointments, "busy_focus_end", return_value=None),
            patch.object(appointments, "busy_reason", return_value="在吃饭"),
            patch.object(
                appointments,
                "is_admin_private",
                side_effect=lambda e: e is admin,
            ),
            patch.object(appointments, "datetime") as clock,
        ):
            clock.now.return_value = now
            await appointments.mark_chat_availability(admin, admin_state)
            await appointments.mark_chat_availability(other, other_state)
            await appointments._handle_availability(matcher, admin)
            matcher.stop_propagation.assert_not_called()
            matcher.finish.assert_not_awaited()
            await appointments._handle_availability(matcher, other)

        self.assertEqual(admin_state, {appointments.ADMIN_BUSY_REPLY_KEY: True})
        self.assertEqual(other_state, {})
        matcher.stop_propagation.assert_not_called()
        matcher.finish.assert_not_awaited()

    async def test_only_admin_can_use_the_urgent_call_during_focus(self) -> None:
        call = Message("快来快来！")
        private = PrivateMessageEvent.model_construct(
            self_id=1001,
            user_id=551,
            sub_type="friend",
            message=call,
        )
        group = GroupMessageEvent.model_construct(
            self_id=1001,
            user_id=551,
            message=call,
            original_message=call,
        )
        old_call = Message("快来！")
        with (
            patch.object(appointments.config, "muse_auto_life_enabled", new=True),
            patch.object(appointments, "busy_focus_end", return_value=Mock()),
            patch.object(
                appointments,
                "is_admin_private",
                side_effect=lambda e: e.user_id == private.user_id,
            ),
            patch.object(
                appointments,
                "is_admin_message",
                side_effect=lambda e: e.user_id == private.user_id,
            ),
        ):
            for event in (
                private,
                group,
                private.model_copy(update={"message": Message("/快来")}),
                group.model_copy(
                    update={
                        "message": old_call,
                        "original_message": MessageSegment.at(1001) + old_call,
                    }
                ),
            ):
                state = {}
                await appointments.mark_chat_availability(event, state)
                self.assertEqual(state, {appointments.URGENT_CALL_KEY: True})
            for event in (
                private.model_copy(update={"user_id": 552}),
                group.model_copy(update={"user_id": 552}),
                group.model_copy(
                    update={
                        "message": old_call,
                        "original_message": old_call,
                    }
                ),
                group.model_copy(
                    update={"original_message": MessageSegment.at(552) + call}
                ),
            ):
                state = {}
                await appointments.mark_chat_availability(event, state)
                self.assertEqual(state, {appointments.FOCUS_WINDOW_KEY: True})

    def test_appointment_matcher_allows_unhandled_messages_to_reach_chat(self) -> None:
        scheduler = SimpleNamespace(scheduler=Mock())
        with (
            patch.object(appointments.config, "muse_auto_life_enabled", new=True),
            patch.object(appointments, "require"),
            patch.object(appointments, "on_message") as register,
            patch.dict(sys.modules, {"nonebot_plugin_apscheduler": scheduler}),
        ):
            appointments.install_life_appointments()

        register.assert_called_once_with(
            rule=appointments._private_friend,
            priority=90,
            block=False,
            handlers=[appointments._handle_availability],
        )

    async def test_due_appointment_sends_one_private_message_to_the_agreed_friend(
        self,
    ) -> None:
        now = datetime(2026, 12, 8, 12, tzinfo=daily_life.BEIJING_TIME)
        confirmation = await appointments.appointment_reply(
            1001, 551, "晚上八点来找我", now
        )
        self.assertIn("20:00", confirmation)
        bot = Mock(spec=appointments.Bot, self_id="1001", send_private_msg=AsyncMock())
        with (
            patch.object(appointments, "get_bots", return_value={"1001": bot}),
            patch.object(appointments, "datetime") as clock,
        ):
            clock.now.return_value = now.replace(hour=19, minute=59)
            await appointments._contact_due()
            bot.send_private_msg.assert_not_awaited()
            clock.now.return_value = now.replace(hour=20)
            await appointments._contact_due()
            await appointments._contact_due()
        bot.send_private_msg.assert_awaited_once()
        self.assertEqual(bot.send_private_msg.await_args.kwargs["user_id"], 551)

    def test_personal_plan_reserves_time_but_can_not_replace_an_agreement(self) -> None:
        now = datetime(2026, 12, 12, 17, tzinfo=daily_life.BEIJING_TIME)
        start = now.replace(hour=20)
        plan = routine.PersonalPlan(
            activity="整理笔记", starts_at=start, duration_minutes=45
        )
        occupied = start + timedelta(minutes=20)
        self.assertIsNone(
            routine.reserve_personal_plan("1001", now, plan, "plan", (occupied,))
        )
        reserved = routine.reserve_personal_plan("1001", now, plan, "plan", ())
        self.assertIsNotNone(reserved)
        plans = routine.personal_plans("1001", now)
        self.assertEqual(routine.busy_reason("1001", occupied, plans), "在整理笔记")
        self.assertEqual(
            routine.next_free_time("1001", occupied, plans),
            start + timedelta(minutes=45),
        )

    def test_personal_project_report_has_real_citations_and_abstention(self) -> None:
        report = project.run_personal_project("1001", date(2026, 12, 8))
        content = report.read_text(encoding="utf-8")
        self.assertIn("4/4", content)
        self.assertIn("/langgraph/persistence", content)
        self.assertIn("现有资料不足", content)
        self.assertEqual(project.latest_project_report("1001"), report)

    async def test_reading_retains_reflection_and_a_link_without_copying_the_source(
        self,
    ) -> None:
        source = reading.BookSource(
            "https://openlibrary.org/works/OL1W", "不会原样入库的资料正文"
        )
        reflection = {
            "takeaway": "熟悉一个人需要时间。",
            "reaction": "我总想马上理解别人，倒是可以慢一点。",
        }
        create = AsyncMock(
            return_value=SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(content=json.dumps(reflection))
                    )
                ],
            )
        )
        client = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=create))
        )
        client.with_options = lambda **_options: client
        book = reading.ReadingPlan(book_title="小王子")
        with patch.object(
            reading, "find_book_sources", AsyncMock(return_value=[source])
        ):
            result = await reading.reflect_on_book(book, "小黎", client, "test-model")
        self.assertIn(reflection["reaction"], result)
        self.assertIn(source.url, result)
        self.assertNotIn(source.text, result)
