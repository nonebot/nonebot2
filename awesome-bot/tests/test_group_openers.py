"""Test the idle opening schedule without connecting to QQ or MiniMax."""

import asyncio
import importlib
import sys
from pathlib import Path
from types import ModuleType
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, Message, MessageSegment

PACKAGE = "_group_openers_subject"
package = ModuleType(PACKAGE)
package.__path__ = [
    str(Path(__file__).resolve().parents[1] / "awesome_bot/plugins/ai_agent")
]
memory = ModuleType(f"{PACKAGE}.memory")
memory.load_history = AsyncMock(return_value=[])
sys.modules[PACKAGE] = package
sys.modules[memory.__name__] = memory
with patch("nonebot.get_plugin_config", side_effect=lambda model: model()):
    group_opener = importlib.import_module(f"{PACKAGE}.group_opener")


def group_event(message_id: int, *, sender: int = 555) -> GroupMessageEvent:
    message = Message("聊书法")
    return GroupMessageEvent.model_construct(
        group_id=20,
        self_id=123,
        user_id=sender,
        message_id=message_id,
        time=message_id,
        message=message,
        original_message=message,
    )


class GroupOpenerTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        settings = group_opener.Config(group_idle_chat_seconds=30)
        self.opener = group_opener.GroupOpener(settings, Mock())
        self.addAsyncCleanup(self.opener.close)
        self.bot = Mock(spec=Bot)
        self.bot.send_group_msg = AsyncMock()
        bot_patch = patch.object(
            group_opener, "get_bots", return_value={"123": self.bot}
        )
        bot_patch.start()
        self.addCleanup(bot_patch.stop)
        self.key = ("123", 20)

    async def test_a_silent_period_gets_one_chance_and_self_messages_do_not_rearm(
        self,
    ) -> None:
        with patch.object(self.opener, "_draft", new_callable=AsyncMock) as draft:
            draft.return_value = None
            await self.opener.observe(group_event(1))
            window = self.opener._windows[self.key]
            window.last_heard -= 31
            await asyncio.wait_for(window.task, timeout=1)
            await self.opener.observe(group_event(2, sender=123))

        self.assertEqual(self.opener._windows, {})
        draft.assert_awaited_once()
        self.bot.send_group_msg.assert_not_awaited()

    async def test_focus_window_skips_the_idle_group_opening(self) -> None:
        with (
            patch.object(self.opener, "_draft", new_callable=AsyncMock) as draft,
            patch.object(
                group_opener.persona_config,
                "muse_auto_life_enabled",
                new=True,
            ),
            patch.object(group_opener, "busy_focus_end", return_value=Mock()),
        ):
            await self.opener.observe(group_event(1))
            window = self.opener._windows[self.key]
            window.last_heard -= 31
            await asyncio.wait_for(window.task, timeout=1)

        draft.assert_not_awaited()
        self.bot.send_group_msg.assert_not_awaited()

    async def test_message_for_another_member_does_not_open_a_topic(self) -> None:
        event = group_event(1)
        event.original_message = MessageSegment.at(888) + event.message
        with patch.object(self.opener, "_draft", new_callable=AsyncMock) as draft:
            await self.opener.observe(event)
            window = self.opener._windows[self.key]
            window.last_heard -= 31
            await asyncio.wait_for(window.task, timeout=1)
        draft.assert_not_awaited()
        self.bot.send_group_msg.assert_not_awaited()

    async def test_new_group_activity_discards_the_old_draft_and_starts_a_new_wait(
        self,
    ) -> None:
        entered = asyncio.Event()
        release = asyncio.Event()

        async def draft(event: GroupMessageEvent) -> str:
            if event.message_id == 1:
                entered.set()
                await release.wait()
                return "上一段接话"
            return "新的接话"

        with patch.object(self.opener, "_draft", side_effect=draft) as mocked:
            await self.opener.observe(group_event(1))
            window = self.opener._windows[self.key]
            window.last_heard -= 31
            await asyncio.wait_for(entered.wait(), timeout=1)
            await self.opener.observe(group_event(2))
            self.assertEqual(window.latest.message_id, 2)
            window.last_heard -= 31
            release.set()
            await asyncio.wait_for(window.task, timeout=1)
            await self.opener.observe(group_event(3))

        self.assertEqual(mocked.await_count, 2)
        self.assertEqual(self.opener._windows, {})
        self.bot.send_group_msg.assert_awaited_once_with(
            group_id=20,
            message=MessageSegment.text("新的接话"),
            _timeout=8,
        )
