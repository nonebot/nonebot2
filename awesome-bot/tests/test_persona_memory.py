"""Verify the connection between the QQ persona tools and the Muse API."""

import json
from datetime import datetime, timezone
from pathlib import Path
from runpy import run_path
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

import httpx
from nonebot.adapters.onebot.v11 import GroupMessageEvent, PrivateMessageEvent
from test_chat_clock import PROMPTS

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
            sub_type="friend",
        )
        other = event.model_copy(update={"user_id": 552, "message_id": 35})
        settings = SimpleNamespace(
            muse_api_token="test",
            muse_api_url="http://muse.local",
            xiaoli_trusted_qq_users={"551", "552"},
        )
        actual_client = httpx.AsyncClient

        def make_client(
            base_url: str,
            headers: dict[str, str],
            timeout: float,
        ) -> httpx.AsyncClient:
            return actual_client(
                base_url=base_url,
                headers=headers,
                timeout=timeout,
                transport=httpx.MockTransport(request_handler),
            )

        driver = SimpleNamespace(config=SimpleNamespace(superusers={"551"}))
        with (
            patch("nonebot.get_plugin_config", return_value=settings),
            patch("nonebot.get_driver", return_value=driver),
        ):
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
        with patch("httpx.AsyncClient") as http:
            denied = await namespace["use_persona_memory"](
                "remember_life", remember, other, "0:0"
            )
            self.assertEqual(json.loads(denied), {"status": "unavailable"})
            http.assert_not_called()

    async def test_life_tools_require_verified_friend_in_private_chat(self) -> None:
        settings = SimpleNamespace(xiaoli_trusted_qq_users={"551"})
        with patch("nonebot.get_plugin_config", return_value=settings):
            namespace = run_path(str(MODULE))

        trusted = PrivateMessageEvent.model_construct(user_id=551, sub_type="friend")
        lookalike = trusted.model_copy(update={"user_id": 552})
        temporary = trusted.model_copy(update={"sub_type": "group"})
        group = GroupMessageEvent.model_construct(user_id=551, sub_type="normal")
        self.assertTrue(namespace["can_share_personal_details"](trusted))

        with patch("httpx.AsyncClient") as http:
            for event in (lookalike, temporary, group):
                self.assertFalse(namespace["can_share_personal_details"](event))
                for tool in ("recall_life", "remember_life"):
                    result = await namespace["use_persona_memory"](
                        tool, {}, event, "0:0"
                    )
                    self.assertEqual(json.loads(result), {"status": "unavailable"})
            http.assert_not_called()

    def test_public_prompt_excludes_private_background_and_life_tools(self) -> None:
        build_prompt = PROMPTS.build_system_prompt
        tuesday_morning = datetime(2026, 12, 8, 2, tzinfo=timezone.utc).timestamp()
        public = build_prompt(tuesday_morning, life_memory=True)
        trusted = build_prompt(tuesday_morning, trusted_private=True, life_memory=True)

        self.assertIn("当前是公开范围", public)
        self.assertNotIn("上海", public)
        self.assertNotIn("recall_life", public)
        self.assertIn("现在是工作时间", public)
        self.assertNotIn("多轮追问", public)
        self.assertIn("住上海", trusted)
        self.assertIn("recall_life", trusted)
        self.assertIn("多轮追问", trusted)
        self.assertNotIn("2004-03-09", trusted)
