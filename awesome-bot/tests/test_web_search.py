"""用模拟的 MiniMax 搜索服务检查查询、资料回传和聊天总结。"""

import json
from time import time
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

import httpx
from nonebot.adapters.onebot.v11 import Message, PrivateMessageEvent
from test_chat_replies import agent

_WEB_HTTP = agent.search_web.__globals__["httpx"]
_SOURCE_URL = "https://nonebot.dev/docs/tutorial/create-project"
_SEARCH_RESPONSE = {
    "base_resp": {"status_code": 0},
    "organic": [
        {
            "title": "NoneBot 项目文档",
            "link": _SOURCE_URL,
            "snippet": "使用 nb create 创建项目。",
            "date": "2026-12-01",
        },
        {"title": "重复结果", "link": _SOURCE_URL, "snippet": "同一页。"},
        {"title": "无效来源", "link": "file:///test", "snippet": "无效链接。"},
    ],
}


class WebSearchTests(IsolatedAsyncioTestCase):
    async def test_chat_searches_then_summarizes_and_adds_verified_link(self) -> None:
        message = Message("查资料总结一下 NoneBot 怎么创建项目")
        event = PrivateMessageEvent.model_construct(
            self_id=123,
            user_id=555,
            message_id=10,
            time=int(time()),
            message=message,
            original_message=message,
            sub_type="friend",
        )
        settings = agent.Config(minimax_enabled=True, minimax_api_key="test-key")
        query = "NoneBot 官方 创建项目"
        calls = [
            SimpleNamespace(
                type="function",
                id=f"search-{index}",
                function=SimpleNamespace(
                    name=agent.WEB_SEARCH_NAME,
                    arguments=json.dumps({"query": query}),
                ),
            )
            for index in range(2)
        ]
        complete = AsyncMock(
            side_effect=[
                SimpleNamespace(
                    choices=[
                        SimpleNamespace(
                            message=Mock(
                                tool_calls=calls,
                                model_dump=Mock(return_value={"role": "assistant"}),
                            )
                        )
                    ]
                ),
                SimpleNamespace(
                    choices=[
                        SimpleNamespace(
                            message=SimpleNamespace(
                                content="先运行 `nb create`，然后进入新建的项目目录。[1]",
                                tool_calls=[],
                            )
                        )
                    ]
                ),
                SimpleNamespace(
                    choices=[
                        SimpleNamespace(
                            finish_reason="stop",
                            message=SimpleNamespace(
                                content="<GOAL>总结官方创建步骤\n<OK>"
                            ),
                        )
                    ]
                ),
            ]
        )
        model = Mock()
        model.with_options.return_value = model
        model.chat.completions.create = complete
        request = Mock(return_value=httpx.Response(200, json=_SEARCH_RESPONSE))
        http = httpx.AsyncClient(transport=httpx.MockTransport(request))
        with (
            patch.object(agent, "config", settings),
            patch.object(agent, "client", model),
            patch.object(agent, "load_history", AsyncMock(return_value=[])),
            patch.object(agent, "is_admin_private", return_value=False),
            patch.object(
                agent,
                "load_personality",
                AsyncMock(return_value=Mock(hints=tuple)),
            ),
            patch.object(
                agent,
                "_format_context_message",
                side_effect=lambda _, text: text,
            ),
            patch.object(_WEB_HTTP, "AsyncClient", return_value=http),
        ):
            text, _, _ = await agent._reply_to_messages(
                Mock(),
                event,
                [event],
                agent._ReplyOptions(mode="text"),
            )

        initial, summary, _ = complete.await_args_list
        self.assertIn(agent.WEB_SEARCH_TOOL, initial.kwargs["tools"])
        observations = [
            item for item in summary.kwargs["messages"] if item["role"] == "tool"
        ]
        request.assert_called_once()
        outgoing = request.call_args.args[0]
        self.assertEqual(outgoing.url.path, "/v1/coding_plan/search")
        self.assertEqual(json.loads(outgoing.content), {"q": query})
        sources = json.loads(observations[0]["content"])["sources"]
        self.assertEqual(len(sources), 1)
        self.assertEqual(sources[0]["snippet"], "使用 nb create 创建项目。")
        limited = json.loads(observations[1]["content"])
        self.assertEqual(limited["status"], "request_limit")
        self.assertEqual(
            text,
            "先运行 `nb create`，然后进入新建的项目目录。[1]"
            f"\n\n来源\n[1] NoneBot 项目文档 {_SOURCE_URL}",
        )
        already_cited = f"可以先运行 nb create。{_SOURCE_URL}"
        self.assertEqual(
            agent.append_search_sources(already_cited, observations),
            already_cited,
        )

    async def test_search_unavailable_does_not_return_a_citation(self) -> None:
        settings = agent.Config(minimax_web_search_api_key="test-key")
        http = httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _: httpx.Response(
                    200, json={"base_resp": {"status_code": 1004}}
                ),
            )
        )
        with patch.object(_WEB_HTTP, "AsyncClient", return_value=http):
            response = await agent.search_web(settings, "公开文档")
        self.assertEqual(json.loads(response)["status"], "unavailable")
        text = "这次搜索暂时没有查到。"
        self.assertEqual(
            agent.append_search_sources(
                text,
                [
                    {
                        "role": "tool",
                        "tool_call_id": "search",
                        "content": response,
                    }
                ],
            ),
            text,
        )

    async def test_search_hides_credentials_and_can_be_disabled(self) -> None:
        settings = agent.Config(minimax_web_search_api_key="test-key")
        result = await agent.search_web(settings, "search for test-key")
        self.assertEqual(json.loads(result)["status"], "invalid_query")
        settings.minimax_web_search_enabled = False
        self.assertFalse(agent.web_search_available(settings))
        result = await agent.search_web(settings, "公开文档")
        self.assertEqual(json.loads(result)["status"], "unavailable")

    async def test_site_filter_excludes_unrelated_domains(self) -> None:
        settings = agent.Config(minimax_web_search_api_key="test-key")
        http = httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _: httpx.Response(200, json=_SEARCH_RESPONSE),
            )
        )
        with patch.object(_WEB_HTTP, "AsyncClient", return_value=http):
            result = await agent.search_web(settings, "site:example.com 公开文档")
        self.assertEqual(json.loads(result)["status"], "no_results")
