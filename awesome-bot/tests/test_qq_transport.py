"""Test replies while a NapCat connection drops or reconnects."""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

from nonebot.adapters.onebot.v11 import Adapter, Bot, Message, PrivateMessageEvent
from nonebot.adapters.onebot.v11.exception import NetworkError

SOURCE = (
    Path(__file__).resolve().parents[1] / "awesome_bot/plugins/ai_agent/qq_transport.py"
)
SPEC = spec_from_file_location("_qq_transport_subject", SOURCE)
assert SPEC is not None and SPEC.loader is not None
transport = module_from_spec(SPEC)
SPEC.loader.exec_module(transport)


class QQTransportTests(IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.adapter = Mock(spec=Adapter)
        self.adapter.connections = {}
        self.adapter.config = SimpleNamespace(api_timeout=10.0)
        self.adapter.onebot_config = SimpleNamespace(onebot_api_roots={})
        self.bot = Bot(self.adapter, "1001")
        self.event = PrivateMessageEvent.model_construct(message_id=42)
        self.message = Message("看到啦")

    async def test_missing_routes_do_not_fall_through_to_http(self) -> None:
        with (
            patch.object(self.bot, "send", new_callable=AsyncMock) as send,
            patch.object(transport, "_RECONNECT_GRACE_SECONDS", new=0.0),
        ):
            self.assertFalse(
                await transport.send_chat_message(self.bot, self.event, self.message),
            )
        send.assert_not_awaited()

    async def test_reply_can_send_after_websocket_reconnects(self) -> None:
        async def reconnect(_delay: float) -> None:
            self.adapter.connections[self.bot.self_id] = SimpleNamespace(closed=False)

        self.adapter.connections[self.bot.self_id] = SimpleNamespace(closed=True)
        with (
            patch.object(self.bot, "send", new_callable=AsyncMock) as send,
            patch.object(
                transport.asyncio,
                "sleep",
                new=AsyncMock(side_effect=reconnect),
            ),
        ):
            delivered = await transport.send_chat_message(
                self.bot,
                self.event,
                self.message,
                _timeout=0.5,
            )
        self.assertTrue(delivered)
        send.assert_awaited_once()
        self.assertEqual(send.await_args.args, (self.event, self.message))
        self.assertGreater(send.await_args.kwargs["_timeout"], 0)
        self.assertLessEqual(send.await_args.kwargs["_timeout"], 0.5)

    async def test_configured_http_transport_still_sends_without_waiting(self) -> None:
        self.adapter.onebot_config.onebot_api_roots[self.bot.self_id] = (
            "http://localhost"
        )
        with patch.object(self.bot, "send", new_callable=AsyncMock) as send:
            self.assertTrue(
                await transport.send_chat_message(self.bot, self.event, self.message),
            )
        send.assert_awaited_once_with(self.event, self.message)

    async def test_ambiguous_network_failure_is_not_retried(self) -> None:
        self.adapter.connections[self.bot.self_id] = SimpleNamespace(closed=False)
        send = AsyncMock(side_effect=NetworkError("HTTP request failed"))
        with patch.object(self.bot, "send", send):
            self.assertFalse(
                await transport.send_chat_message(self.bot, self.event, self.message),
            )
        send.assert_awaited_once_with(self.event, self.message)
