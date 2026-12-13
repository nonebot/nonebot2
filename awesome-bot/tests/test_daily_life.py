"""Daily life is produced from persona memory without a QQ message event."""

import asyncio
import importlib
import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import ModuleType, SimpleNamespace
from typing import Any
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

import httpx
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
    daily_life = importlib.import_module(f"{PACKAGE}.life.daily_life")
    life_time = importlib.import_module(f"{PACKAGE}.life.life_time")
    routine = importlib.import_module(f"{PACKAGE}.life.life_routine")
    appointments = importlib.import_module(f"{PACKAGE}.life.life_appointments")
    reading = importlib.import_module(f"{PACKAGE}.life.life_reading")
    project = importlib.import_module(f"{PACKAGE}.life.life_project")
    life_events = importlib.import_module(f"{PACKAGE}.life.life_events")
    muse_life = importlib.import_module(f"{PACKAGE}.memory.muse_life")
    planning = importlib.import_module(f"{PACKAGE}.planning_agent")
    persona = importlib.import_module(f"{PACKAGE}.memory.persona_memory")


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
            "planned_start": "2026-12-12T15:00:00+08:00",
            "planned_end": "2026-12-12T16:00:00+08:00",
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
        self.assertEqual(reference["今天的角色记录"], [])
        self.assertEqual(reference["近期的角色记录"], [])
        self.assertEqual(
            reference["北京时间与活动时段"]["now"],
            "2026-12-07T09:00:00+08:00",
        )
        self.assertEqual(
            stores,
            [
                {
                    **plan,
                    "recorded_at": "2026-12-07T09:00:00+08:00",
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
        lunches = (routine.meals_for(str(bot), today)[1] for bot in range(50))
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
            self.assertEqual(first["时间"], "今天12:00")
            due = int(end.timestamp())
            self.assertEqual(appointments._due_appointments(1001, due), [])
            accepted = await appointments.appointment_reply(
                1001,
                551,
                "好",
                now + timedelta(minutes=1),
            )
        self.assertEqual(accepted["约聊状态"], "已确认，到时主动联系")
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
                [
                    {},
                    {"约聊状态": "现在暂时有事，已经安排到时联系", "时间": "今天11:00"},
                ],
            )
            acknowledged = await appointments.appointment_reply(1001, 551, "好", now)
            self.assertEqual(acknowledged, {})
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

        register.assert_called_once()
        options = register.call_args.kwargs
        self.assertIs(options["rule"], appointments._private_friend)
        self.assertEqual(options["priority"], 90)
        self.assertFalse(options["block"])
        self.assertEqual(len(options["handlers"]), 1)

    async def test_due_appointment_sends_one_private_message_to_the_agreed_friend(
        self,
    ) -> None:
        now = datetime(2026, 12, 8, 12, tzinfo=daily_life.BEIJING_TIME)
        confirmation = await appointments.appointment_reply(
            1001, 551, "晚上八点来找我", now
        )
        self.assertEqual(confirmation["时间"], "今天20:00")
        bot = Mock(spec=appointments.Bot, self_id="1001", send_private_msg=AsyncMock())
        with (
            patch.object(appointments, "get_bots", return_value={"1001": bot}),
            patch.object(appointments, "datetime") as clock,
            patch.object(
                appointments,
                "draft_short_reply",
                AsyncMock(return_value="现在有空没"),
            ) as generate,
        ):
            clock.now.return_value = now.replace(hour=19, minute=59)
            await appointments._contact_due()
            bot.send_private_msg.assert_not_awaited()
            clock.now.return_value = now.replace(hour=20)
            await appointments._contact_due()
            await appointments._contact_due()
        bot.send_private_msg.assert_awaited_once()
        generate.assert_awaited_once()
        self.assertEqual(
            bot.send_private_msg.await_args.kwargs,
            {"user_id": 551, "message": "现在有空没"},
        )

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

    def test_time_snapshot_covers_work_meals_plans_and_public_scope(self) -> None:
        day = datetime(2026, 12, 7, 12, tzinfo=daily_life.BEIJING_TIME)
        lunch = routine.meals_for("1001", day)[1]
        plan_start = day.replace(hour=20)
        plan = routine.Activity(
            "整理笔记", plan_start, plan_start + timedelta(minutes=45)
        )
        at_lunch = lunch.arrived + timedelta(minutes=5)
        private = life_time.life_time_snapshot(
            "1001", at_lunch, trusted=True, plans=(plan,)
        )
        public = life_time.life_time_snapshot(
            "1001", at_lunch, trusted=False, plans=(plan,)
        )
        self.assertEqual(private["meals"], public["meals"])
        self.assertEqual(private["meals"][1]["state"], "eating")
        self.assertEqual(private["current_activity"]["elapsed_minutes"], 5)
        self.assertEqual(private["personal_plans"][0]["duration_minutes"], 45)
        self.assertEqual(public["personal_plans"], [])
        self.assertNotIn("整理笔记", json.dumps(public, ensure_ascii=False))
        self.assertIsNone(private["meals"][1]["finished_at"])
        after_lunch = life_time.life_time_snapshot(
            "1001", lunch.finished + timedelta(minutes=70), trusted=False
        )
        self.assertEqual(after_lunch["meals"][1]["minutes_since_finished"], 70)
        during_plan = life_time.life_time_snapshot(
            "1001", plan_start + timedelta(minutes=10), trusted=False, plans=(plan,)
        )
        self.assertNotIn("整理笔记", json.dumps(during_plan, ensure_ascii=False))
        self.assertNotIn("20:45", json.dumps(during_plan, ensure_ascii=False))
        work = life_time.life_time_snapshot("1001", day.replace(hour=10), trusted=False)
        self.assertEqual(work["current_activity"]["activity"], "上午工作")

    def test_time_calculation_requires_valid_interval(self) -> None:
        now = datetime(2026, 12, 7, 14, tzinfo=daily_life.BEIJING_TIME)
        result = life_time.calculate_interval(
            "2026-12-07T12:00:00+08:00", "2026-12-07T13:00:00+08:00", now
        )
        self.assertEqual(result["duration_minutes"], 60)
        self.assertEqual(result["elapsed_minutes"], 60)
        with self.assertRaises(ValueError):
            life_time.calculate_interval("2026-12-07T12:00", "2026-12-07T13:00", now)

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

    async def test_routine_events_advance_once_and_replay_after_restart(self) -> None:
        class FakeMuse:
            def __init__(self) -> None:
                self.events: dict[str, Any] = {}
                self.writes = 0

            async def search_events(self, _persona: str, **options: object):
                event = self.events.get(str(options.get("event_id")))
                return muse_life.LifeEventSearch(
                    skill_version="test", events=[event] if event else []
                )

            async def put_event(
                self,
                _persona: str,
                event_id: str,
                event: Any,
                *,
                request_id: str,
                expected_revision: int,
            ):
                assert request_id
                old = self.events.get(event_id)
                revision = old.revision if old else 0
                assert expected_revision == revision
                stored = muse_life.StoredLifeEvent(
                    **event.model_dump(), event_id=event_id, revision=revision + 1
                )
                self.events[event_id] = stored
                self.writes += 1
                return muse_life.LifeEventWrite(event=stored, skill_version="test")

        muse = FakeMuse()
        midnight = datetime(2026, 12, 8, 0, tzinfo=daily_life.BEIJING_TIME)
        lunch = routine.meals_for("1001", midnight)[1]
        event_id = "meal-2026-12-08-2"
        await life_events.sync_routine_events(muse, "1001", midnight)
        self.assertEqual(muse.events[event_id].state, "planned")

        after_lunch = lunch.finished + timedelta(minutes=1)
        await life_events.sync_routine_events(muse, "1001", after_lunch)
        stored = muse.events[event_id]
        self.assertEqual(stored.state, "done")
        self.assertEqual(stored.actual_start, lunch.arrived)
        self.assertEqual(stored.actual_end, lunch.finished)
        count = muse.writes
        await life_events.sync_routine_events(muse, "1001", after_lunch)
        self.assertEqual(muse.writes, count)

    async def test_mentioned_meal_needs_the_matching_routine_dish(self) -> None:
        noon = datetime(2026, 12, 8, 12, tzinfo=daily_life.BEIJING_TIME)
        meal = routine.meals_for("1001", noon)[1]
        write = AsyncMock()
        with patch.object(life_events, "persist_life_event", write):
            matched = await life_events.sync_mentioned_meal(
                SimpleNamespace(), "1001", noon, f"今天午饭吃了{meal.dish}"
            )
            unmatched = await life_events.sync_mentioned_meal(
                SimpleNamespace(), "1001", noon, "今天午饭换了别的菜"
            )
        self.assertTrue(matched)
        self.assertFalse(unmatched)
        self.assertEqual(write.await_args_list[-1].args[2], "meal-2026-12-08-2")
        self.assertEqual(write.await_args_list[-1].args[3].state, "done")

    async def test_muse_event_request_matches_shared_contract(self) -> None:
        event = muse_life.LifeEvent(
            title="午饭",
            content="计划吃番茄牛腩面。",
            kind="meal",
            state="planned",
            on_date=date(2026, 12, 8),
            planned_start="2026-12-08T12:00:00+08:00",
            planned_end="2026-12-08T12:30:00+08:00",
            source="routine",
            visibility="public",
        )
        seen: list[dict] = []

        def serve(request: httpx.Request) -> httpx.Response:
            self.assertEqual(request.method, "PUT")
            self.assertEqual(
                request.url.path, "/v1/personas/xiaoli/1001/events/lunch-2026-12-08"
            )
            self.assertEqual(request.headers["Authorization"], "Bearer test-token")
            body = json.loads(request.content)
            seen.append(body)
            return httpx.Response(
                200,
                json={
                    "event": {
                        **body["event"],
                        "event_id": "lunch-2026-12-08",
                        "revision": 1,
                    },
                    "skill_version": "v1",
                },
            )

        transport = httpx.MockTransport(serve)

        def test_http(_client: Any) -> httpx.AsyncClient:
            return httpx.AsyncClient(
                base_url="http://muse.test",
                headers={"Authorization": "Bearer test-token"},
                transport=transport,
            )

        with patch.object(muse_life.MuseLifeClient, "_http", test_http):
            client = muse_life.MuseLifeClient("http://muse.test", "test-token")
            result = await client.put_event(
                "1001",
                "lunch-2026-12-08",
                event,
                request_id="lunch-planned",
                expected_revision=0,
            )
        self.assertEqual(result.event.state, "planned")
        self.assertEqual(seen[0]["expected_revision"], 0)
        self.assertEqual(seen[0]["event"]["planned_start"], "2026-12-08T12:00:00+08:00")

    async def test_planner_rejects_invalid_dependencies_before_reply(self) -> None:
        invalid = {
            "decision": "ready",
            "steps": [
                {
                    "action": "安排会议",
                    "depends_on": [2],
                    "required_inputs": [],
                    "verification": "检查日历结果",
                }
            ],
            "missing_information": [],
            "summary": "已经安排好",
        }
        create = AsyncMock(
            return_value=SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(content=json.dumps(invalid))
                    )
                ]
            )
        )
        client = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=create))
        )
        client.with_options = lambda **_options: client
        answer = await planning.plan_task(
            client,
            "test-model",
            {"goal": "安排会议", "constraints": ["下午完成"]},
            muse=None,
            now=datetime(2026, 12, 8, 9, tzinfo=daily_life.BEIJING_TIME).timestamp(),
        )
        self.assertIn("error", json.loads(answer))
        create.assert_awaited_once()

    async def test_planner_uses_registered_muse_skill_as_reference(self) -> None:
        plan = {
            "decision": "clarify",
            "steps": [],
            "missing_information": ["会议日期"],
            "summary": "先确认日期再安排。",
        }
        create = AsyncMock(
            side_effect=[
                SimpleNamespace(
                    choices=[
                        SimpleNamespace(message=SimpleNamespace(content="calendar"))
                    ]
                ),
                SimpleNamespace(
                    choices=[
                        SimpleNamespace(
                            message=SimpleNamespace(content=json.dumps(plan))
                        )
                    ]
                ),
            ]
        )
        client = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=create))
        )
        client.with_options = lambda **_options: client
        muse = SimpleNamespace(
            task_skills=AsyncMock(
                return_value=[
                    muse_life.TaskSkillSummary(
                        name="calendar", description="安排日程", version="v1"
                    )
                ]
            ),
            task_skill=AsyncMock(
                return_value=muse_life.TaskSkill(
                    name="calendar",
                    description="安排日程",
                    version="v1",
                    content="先查可用时间，再确认日期。",
                )
            ),
        )
        answer = await planning.plan_task(
            client,
            "test-model",
            {"goal": "安排会议"},
            muse=muse,
            now=datetime(2026, 12, 8, 9, tzinfo=daily_life.BEIJING_TIME).timestamp(),
        )
        self.assertEqual(json.loads(answer)["missing_information"], ["会议日期"])
        muse.task_skill.assert_awaited_once_with("calendar")
        context = json.loads(create.await_args_list[1].kwargs["messages"][1]["content"])
        self.assertEqual(context["已选任务技能"]["version"], "v1")
        self.assertIn("先查可用时间", context["已选任务技能"]["content"])

    async def test_group_life_lookup_returns_only_public_events(self) -> None:
        event = muse_life.LifeEvent(
            title="午饭",
            content="中午吃了面。",
            kind="meal",
            state="done",
            on_date=date(2026, 12, 8),
            actual_start="2026-12-08T12:00:00+08:00",
            actual_end="2026-12-08T12:30:00+08:00",
            source="routine",
            visibility="public",
        )
        public = muse_life.StoredLifeEvent(
            **event.model_dump(), event_id="lunch", revision=1
        )
        private = muse_life.StoredLifeEvent(
            **event.model_dump(exclude={"visibility"}),
            visibility="trusted",
            event_id="private",
            revision=1,
        )
        fake_muse = SimpleNamespace(
            search_events=AsyncMock(
                return_value=muse_life.LifeEventSearch(
                    skill_version="v1", events=[public, private]
                )
            )
        )
        group = GroupMessageEvent.model_construct(self_id=1001, user_id=2002)
        with (
            patch.object(persona.config, "muse_api_token", "test-token"),
            patch.object(persona.config, "muse_life_events_enabled", new=True),
            patch.object(persona, "life_client", return_value=fake_muse),
        ):
            self.assertEqual(
                persona.available_persona_tools(group, public_life=False), []
            )
            names = [
                tool["function"]["name"]
                for tool in persona.available_persona_tools(group, public_life=True)
            ]
            self.assertEqual(names, ["recall_public_life"])
            answer = await persona.use_persona_memory(
                "recall_public_life", {"on_date": "2026-12-08"}, group, "0:0"
            )
        memories = json.loads(answer)["memories"]
        self.assertEqual([item["event_id"] for item in memories], ["lunch"])

    def test_migrated_muse_event_without_exact_times_remains_searchable(self) -> None:
        legacy = muse_life.StoredLifeEvent.model_validate(
            {
                "event_id": "legacy-abc123",
                "revision": 1,
                "title": "去书店",
                "content": "那天逛了书店。",
                "kind": "other",
                "state": "done",
                "on_date": "2026-12-08",
                "planned_start": None,
                "planned_end": None,
                "actual_start": None,
                "actual_end": None,
                "source": "tool",
                "visibility": "trusted",
            }
        )
        self.assertEqual(legacy.state, "done")
        self.assertIsNone(legacy.actual_start)
