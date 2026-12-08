"""Exercise QQ poke routing with NoneBot and a simulated OneBot connection."""

import importlib
import sys
from collections import defaultdict
from contextlib import ExitStack
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

from nonebot import on_message, on_notice
from nonebot.adapters.onebot.v11 import (
    Bot,
    GroupMessageEvent,
    Message,
    MessageSegment,
    PokeNotifyEvent,
    PrivateMessageEvent,
)
from nonebot.adapters.onebot.v11.exception import ActionFailed
from nonebot.config import Config
from nonebot.message import handle_event
from nonebot.rule import TrieRule

PACKAGE = "_poke_subject"
package = ModuleType(PACKAGE)
package.__path__ = [
    str(Path(__file__).resolve().parents[1] / "awesome_bot/plugins/ai_agent")
]
personality = ModuleType(f"{PACKAGE}.personality")
personality.load_personality = AsyncMock(return_value=Mock(hints=Mock(return_value=())))
storage = SimpleNamespace(api=SimpleNamespace(get_recent_messages=AsyncMock()))
with (
    patch.dict(sys.modules, {PACKAGE: package, personality.__name__: personality}),
    patch("nonebot.require", return_value=storage),
):
    poke = importlib.import_module(f"{PACKAGE}.poke")

SETTINGS = SimpleNamespace(
    chat_model="test",
    chat_history_limit=30,
    chat_history_max_chars=12000,
)


def notice(*, group_id: int | None = None, target_id: int = 123) -> PokeNotifyEvent:
    return PokeNotifyEvent.model_validate(
        {
            "post_type": "notice",
            "notice_type": "notify",
            "sub_type": "poke",
            "time": 100,
            "self_id": 123,
            "user_id": 789,
            "target_id": target_id,
            "group_id": group_id,
        }
    )


class PokeTests(IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.bot = Mock(
            spec=Bot,
            type="OneBot V11",
            self_id="123",
            call_api=AsyncMock(),
            send=AsyncMock(),
        )
        self.group_busy = Mock(return_value=False)
        self.history = AsyncMock(return_value=[])
        isolated = ExitStack()
        self.addCleanup(isolated.close)
        isolated.enter_context(patch.object(poke, "_recent_pokes", set()))
        isolated.enter_context(
            patch.object(storage.api, "get_recent_messages", self.history),
        )
        matchers = defaultdict(list)
        isolated.enter_context(
            patch("nonebot.internal.matcher.matcher.matchers", matchers),
        )
        isolated.enter_context(patch("nonebot.message.matchers", matchers))
        isolated.enter_context(
            patch.object(TrieRule, "prefix", type(TrieRule.prefix)()),
        )
        isolated.enter_context(
            patch(
                "nonebot.rule.get_driver",
                return_value=SimpleNamespace(config=Config()),
            )
        )

    async def test_notice_uses_conversation_context(self) -> None:
        reply = SimpleNamespace(message=SimpleNamespace(content="刚才那段我也笑到了"))
        complete = AsyncMock(return_value=SimpleNamespace(choices=[reply]))
        client = Mock()
        client.with_options.return_value.chat.completions.create = complete
        poke.install_poke_handlers(SETTINGS, client, self.group_busy)
        event = notice(group_id=456)
        self.history.return_value = [
            {
                "time": 99,
                "direction": "incoming",
                "user_id": 789,
                "sender": {},
                "text_content": "那张图笑死我了",
                "message": [],
            }
        ]

        with patch.object(poke, "random", return_value=0.69):
            await handle_event(self.bot, event)

        self.history.assert_awaited_once_with(
            self_id="123",
            message_type="group",
            target_id="456",
            current_message_id=None,
            limit=12,
        )
        messages = complete.await_args.kwargs["messages"]
        self.assertIn("那张图笑死我了", messages[-2]["content"])
        self.assertIn("戳了你一下", messages[-1]["content"])
        self.bot.send.assert_awaited_once_with(
            event,
            "刚才那段我也笑到了",
            at_sender=True,
        )
        self.bot.call_api.assert_not_awaited()

    async def test_silent_pokes_do_not_fall_through_to_status(self) -> None:
        status = AsyncMock()

        async def status_probe() -> None:
            await status()

        poke.install_poke_handlers(SETTINGS, None, self.group_busy)
        on_notice(priority=10, handlers=[status_probe])
        on_message(priority=10, handlers=[status_probe])
        message = Message(MessageSegment("poke", {}))
        private = PrivateMessageEvent.model_construct(
            post_type="message",
            message_type="private",
            sub_type="friend",
            self_id=123,
            user_id=789,
            message_id=1,
            time=100,
            message=message,
            original_message=message,
        )
        with patch.object(poke, "random", return_value=0.7):
            await handle_event(self.bot, notice())
            await handle_event(self.bot, private)

        status.assert_not_awaited()
        self.history.assert_not_awaited()
        self.bot.send.assert_not_awaited()

    async def test_ignores_pokes_for_other_people(self) -> None:
        poke.install_poke_handlers(SETTINGS, None, self.group_busy)
        with patch.object(poke, "random", return_value=0):
            await handle_event(self.bot, notice(group_id=456, target_id=999))

        self.history.assert_not_awaited()
        self.bot.send.assert_not_awaited()

    async def test_active_group_chat_suppresses_poke_replies(self) -> None:
        poke.install_poke_handlers(SETTINGS, None, self.group_busy)
        self.history.return_value = [
            *({"time": 99, "direction": "incoming", "user_id": 789} for _ in range(4)),
            {"time": 100, "direction": "outgoing", "user_id": 123},
        ]
        with (
            patch.object(poke, "random", return_value=0) as draw,
            patch.object(poke, "time", return_value=100),
        ):
            await handle_event(self.bot, notice(group_id=456))
            self.group_busy.return_value = True
            await handle_event(self.bot, notice(group_id=456))

        draw.assert_called_once_with()
        self.history.assert_awaited_once()
        self.bot.send.assert_not_awaited()

    async def test_group_command_pokes_only_the_sender(self) -> None:
        poke.install_poke_handlers(SETTINGS, None, self.group_busy)
        message = Message("/戳我")
        command = GroupMessageEvent.model_construct(
            post_type="message",
            message_type="group",
            sub_type="normal",
            self_id=123,
            user_id=789,
            group_id=456,
            message_id=1,
            time=100,
            message=message,
            original_message=message,
        )
        await handle_event(self.bot, command)
        await handle_event(self.bot, command)
        self.bot.call_api.assert_awaited_once_with(
            "send_poke",
            user_id=789,
            group_id=456,
            _timeout=5,
        )
        self.bot.send.assert_not_awaited()

    async def test_private_command_falls_back_to_text(self) -> None:
        command = PrivateMessageEvent.model_construct(
            self_id=123,
            user_id=789,
            sub_type="friend",
        )
        self.bot.call_api.side_effect = ActionFailed()
        await poke.handle_poke_command(self.bot, command)
        self.bot.call_api.assert_awaited_once_with("send_poke", user_id=789, _timeout=5)
        self.bot.send.assert_awaited_once_with(
            command,
            "在呢，刚才戳不回去",
            at_sender=False,
        )
