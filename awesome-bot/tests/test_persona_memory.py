"""Verify the connection between the QQ persona tools and the Muse API."""

import json
from pathlib import Path
from runpy import run_path
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

import httpx
from nonebot.adapters.onebot.v11 import PrivateMessageEvent

MODULE = (
    Path(__file__).resolve().parents[1]
    / "awesome_bot/plugins/ai_agent/persona_memory.py"
)


class PersonaMemoryTests(IsolatedAsyncioTestCase):
    async def test_same_bot_scope_and_stable_write_id(self) -> None:
        requests = []

        def request_handler(request: httpx.Request) -> httpx.Response:
            requests.append((request.url.path, json.loads(request.content)))
            return httpx.Response(200, json={"skill": "xiaoli-life", "memories": []})

        event = PrivateMessageEvent.model_construct(
            self_id=1001,
            user_id=551,
            time=1796630400,
            message_id=34,
            message_type="private",
        )
        other = event.model_copy(update={"user_id": 552, "message_id": 35})
        settings = SimpleNamespace(
            muse_api_token="test", muse_api_url="http://muse.local"
        )
        actual_client = httpx.AsyncClient

        def make_client(
            base_url: str, headers: dict[str, str], timeout: float,
        ) -> httpx.AsyncClient:
            return actual_client(
                base_url=base_url, headers=headers, timeout=timeout,
                transport=httpx.MockTransport(request_handler),
            )

        with patch("nonebot.get_plugin_config", return_value=settings):
            namespace = run_path(str(MODULE))
        remember = {
            "title": "买早餐",
            "content": "买了一个芝麻烧饼。",
            "topics": ["日常"],
        }
        with patch("httpx.AsyncClient", side_effect=make_client):
            await namespace["use_persona_memory"](
                "remember_life", remember, event, "1:0"
            )
            await namespace["use_persona_memory"](
                "remember_life", remember, event, "1:0"
            )
            await namespace["use_persona_memory"](
                "recall_life", {"query": "烧饼"}, other, "0:0"
            )
        self.assertEqual(requests[0], requests[1])
        self.assertEqual(requests[0][0], "/v1/personas/xiaoli/1001/memories")
        self.assertEqual(requests[2], (requests[0][0] + "/search", {"query": "烧饼"}))
