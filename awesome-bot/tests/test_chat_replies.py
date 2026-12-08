"""Verify QQ message boundaries with a simulated model and OneBot adapter."""

import importlib
import sys
from pathlib import Path
from types import ModuleType
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

from nonebot.adapters.onebot.v11 import (
    GroupMessageEvent,
    Message,
    MessageSegment,
    PrivateMessageEvent,
)
from nonebot.adapters.onebot.v11.exception import ActionFailed

PACKAGE = "_chat_replies_subject"
package = ModuleType(PACKAGE)
package.__path__ = [
    str(Path(__file__).resolve().parents[1] / "awesome_bot/plugins/ai_agent")
]
modules = {PACKAGE: package}
for name, exports in {
    "daily_life": {"install_life_schedule": Mock()},
    "long_term": {"queue_private_messages": Mock()},
    "memory": {"load_history": AsyncMock(), "format_user_message": Mock()},
    "tools": {"TOOLS": [], "search_memory": AsyncMock()},
}.items():
    stub = ModuleType(f"{PACKAGE}.{name}")
    vars(stub).update(exports)
    modules[stub.__name__] = stub
with (
    patch.dict(sys.modules, modules),
    patch("nonebot.on_message"),
    patch("nonebot.get_plugin_config", side_effect=lambda model: model()),
):
    agent = importlib.import_module(f"{PACKAGE}.agent")

BURST = "<QQ_SPLIT>\n你这也太拼了\n先吃点东西吧"


class ChatReplyTests(IsolatedAsyncioTestCase):
    async def test_group_reply_sends_each_short_message_and_quotes_once(self) -> None:
        event = GroupMessageEvent.model_construct(
            group_id=20, message_id=10, message=Message(), original_message=Message(),
        )
        bot = Mock(send=AsyncMock())
        draft = AsyncMock(return_value=(BURST, [555], False, None))
        with (
            patch.object(agent, "_generate_reply", draft),
            patch.object(agent, "should_quote_group_reply", return_value=True),
        ):
            await agent._reply_directly(bot, [event], {}, "group:20")

        first, second = bot.send.await_args_list
        self.assertEqual(first.args[1][0], MessageSegment.at(555))
        self.assertEqual(first.args[1].extract_plain_text().strip(), "你这也太拼了")
        self.assertTrue(first.kwargs["reply_message"])
        self.assertEqual(list(second.args[1]), [MessageSegment.text("先吃点东西吧")])
        self.assertFalse(second.kwargs["reply_message"])

    async def test_private_reply_preserves_multiline_code_and_links(self) -> None:
        event = PrivateMessageEvent.model_construct(
            message_id=10, message=Message(), original_message=Message(),
        )
        bot = Mock(send=AsyncMock())
        text = "可以这样写。\n\n```py\nprint('你好！')\n```\nhttps://example.com/?a=1"
        draft = AsyncMock(return_value=(text, [], False, None))
        with patch.object(agent, "_generate_reply", draft):
            await agent._reply_directly(bot, [event], {}, "private:10")

        bot.send.assert_awaited_once()
        self.assertEqual(list(bot.send.await_args.args[1]), [MessageSegment.text(text)])

    async def test_voice_sends_once_or_falls_back_to_ordered_text(self) -> None:
        event = PrivateMessageEvent.model_construct(
            message_id=10, message=Message(), original_message=Message(),
        )
        record = MessageSegment.record("speech-id")
        draft = AsyncMock(return_value=(BURST, [], True, None))
        synthesize = AsyncMock(return_value=record)
        with (
            patch.object(agent, "_generate_reply", draft),
            patch.object(agent, "synthesize_voice", synthesize),
        ):
            bot = Mock(send=AsyncMock())
            await agent._reply_directly(bot, [event], {}, "private:10")
            bot.send.assert_awaited_once()
            self.assertEqual(list(bot.send.await_args.args[1]), [record])
            synthesize.assert_awaited_once_with(
                "你这也太拼了\n先吃点东西吧", timeout=None,
            )

            bot = Mock(send=AsyncMock(side_effect=[ActionFailed(), None, None]))
            await agent._reply_directly(bot, [event], {}, "private:10")

        audio, first, second = bot.send.await_args_list
        self.assertEqual(list(audio.args[1]), [record])
        self.assertEqual(list(first.args[1]), [MessageSegment.text("你这也太拼了")])
        self.assertEqual(list(second.args[1]), [MessageSegment.text("先吃点东西吧")])
