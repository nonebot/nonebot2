"""Check target selection and which context is shared across QQ conversations."""

import importlib
import json
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

from nonebot.adapters.onebot.v11 import Message, MessageSegment, PrivateMessageEvent

PACKAGE = "_group_bridge_subject"
package = ModuleType(PACKAGE)
package.__path__ = [
    str(Path(__file__).resolve().parents[1] / "awesome_bot/plugins/ai_agent")
]
memory = ModuleType(f"{PACKAGE}.memory")
memory.load_history = AsyncMock()
memory.load_conversation_history = AsyncMock()
persona = ModuleType(f"{PACKAGE}.persona_memory")
persona.can_share_personal_details = Mock(return_value=False)
persona.is_admin_private = Mock(return_value=True)

with (
    patch.dict(
        sys.modules,
        {PACKAGE: package, memory.__name__: memory, persona.__name__: persona},
    ),
    patch("nonebot.require", return_value=SimpleNamespace(api=SimpleNamespace())),
):
    bridge_module = importlib.import_module(f"{PACKAGE}.group_bridge")
    settings_module = importlib.import_module(f"{PACKAGE}.config")


@asynccontextmanager
async def reply_slot(_self_id: int, _group_id: int) -> AsyncIterator[None]:
    yield


class GroupBridgeTests(IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.bridge = bridge_module.GroupBridge(
            settings_module.Config(), Mock(), reply_slot
        )
        self.event = PrivateMessageEvent.model_construct(
            self_id=123,
            user_id=456,
            message_id=10,
        )
        self.bot = SimpleNamespace(
            get_group_member_info=AsyncMock(
                return_value={"group_id": 70001, "user_id": 456}
            ),
            send_group_msg=AsyncMock(),
        )
        self.target = SimpleNamespace(group_id=70001, message_id=87, text="群里原话")

    async def test_multiple_recent_groups_require_an_explicit_target(self) -> None:
        lookup = AsyncMock(return_value=[self.target, SimpleNamespace(group_id=70002)])
        with (
            patch.object(
                bridge_module.storage.api,
                "find_recent_group_messages_by_sender",
                lookup,
                create=True,
            ),
            self.assertRaisesRegex(bridge_module.GroupBridgeError, "70001、70002"),
        ):
            await self.bridge.reply_to_group(self.bot, self.event, "")
        self.bot.get_group_member_info.assert_not_called()
        self.bot.send_group_msg.assert_not_called()

    async def test_group_reply_only_uses_group_context_and_quotes_the_source(
        self,
    ) -> None:
        lookup = AsyncMock(return_value=[self.target])
        valid = AsyncMock(return_value=True)
        history = AsyncMock(return_value=[{"role": "user", "content": "群聊历史"}])
        with (
            patch.object(
                bridge_module.storage.api,
                "find_recent_group_messages_by_sender",
                lookup,
                create=True,
            ),
            patch.object(
                bridge_module.storage.api,
                "can_reply_to_group_message",
                valid,
                create=True,
            ),
            patch.object(self.bridge, "_group_history", history),
            patch.object(
                bridge_module, "load_history", new_callable=AsyncMock
            ) as private,
            patch.object(
                self.bridge,
                "_write_reply",
                new_callable=AsyncMock,
                return_value="群里回复",
            ) as write,
        ):
            await self.bridge.reply_to_group(self.bot, self.event, "70001")

        self.assertEqual(
            self.bot.get_group_member_info.await_args.kwargs["user_id"], 456
        )
        self.assertEqual(lookup.await_args.kwargs["group_id"], 70001)
        self.assertEqual(valid.await_count, 2)
        private.assert_not_called()
        self.assertEqual(
            write.await_args.args[0][-1]["content"], "要回复的群消息\n群里原话"
        )
        self.bot.send_group_msg.assert_awaited_once_with(
            group_id=70001,
            message=Message(MessageSegment.reply(87) + MessageSegment.text("群里回复")),
            _timeout=5,
        )

    async def test_private_answer_reads_both_scopes_only_after_membership(self) -> None:
        group = [{"role": "user", "content": "群聊历史"}]
        private = [{"role": "assistant", "content": "自己的私聊历史"}]
        with (
            patch.object(
                self.bridge,
                "_group_history",
                new_callable=AsyncMock,
                return_value=group,
            ) as group_history,
            patch.object(
                bridge_module,
                "load_history",
                new_callable=AsyncMock,
                return_value=private,
            ),
            patch.object(
                self.bridge,
                "_write_reply",
                new_callable=AsyncMock,
                return_value="只在私聊回",
            ) as write,
        ):
            self.assertEqual(
                await self.bridge.read_group(self.bot, self.event, "70001 刚才聊什么"),
                "只在私聊回",
            )
            self.bot.get_group_member_info.return_value = {
                "group_id": 70002,
                "user_id": 456,
            }
            with self.assertRaises(bridge_module.GroupBridgeError):
                await self.bridge.read_group(self.bot, self.event, "70001")

        group_history.assert_awaited_once_with(123, 70001)
        context = json.loads(write.await_args.args[0][-1]["content"])
        self.assertEqual(context["这个群的近期聊天"], group)
        self.assertEqual(context["与你私聊的近期聊天"], private)
        self.bot.send_group_msg.assert_not_called()
