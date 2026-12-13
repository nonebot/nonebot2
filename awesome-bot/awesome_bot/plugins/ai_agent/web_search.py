"""给 QQ 聊天模型提供 MiniMax M Plan 的公开网页搜索结果。"""

import asyncio
import json
import re
from collections.abc import Sequence
from urllib.parse import urlsplit

import httpx
from nonebot import logger
from openai.types.chat import ChatCompletionMessageParam, ChatCompletionToolUnionParam

from .config import Config

WEB_SEARCH_NAME = "search_web"
_TIMEOUT_SECONDS = 4.0
_MAX_QUERY_LENGTH = 250
_MAX_RESULTS = 5
_MAX_SOURCES_IN_REPLY = 3
_MAX_LINK_LENGTH = 2048
_REFERENCE = re.compile(r"\[(\d{1,2})\]")
_SITE = re.compile(r"(?:^|\s)site:([a-z0-9-]+(?:\.[a-z0-9-]+)+)(?=\s|$)", re.IGNORECASE)

WEB_SEARCH_TOOL: ChatCompletionToolUnionParam = {
    "type": "function",
    "function": {
        "name": WEB_SEARCH_NAME,
        "description": (
            "搜索公开网页。用于核实不确定或会变化的事实，或对方要求查公开资料时。"
            "使用简短的公开关键词，敏感信息和会话记录留在当前会话中。"
            "明确要求查官方资料且知道官方域名时，可加 site:域名 限定来源。"
            "返回标题、链接、日期与摘要。结合结果用自己的话回答，"
            "正文用 [编号] 标明依据。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "公开网页搜索关键词",
                    "minLength": 1,
                    "maxLength": _MAX_QUERY_LENGTH,
                }
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
}


def _search_key(settings: Config) -> str:
    if not settings.minimax_web_search_enabled:
        return ""
    dedicated = settings.minimax_web_search_api_key.get_secret_value()
    return dedicated or (
        settings.minimax_api_key.get_secret_value() if settings.minimax_enabled else ""
    )


def web_search_available(settings: Config) -> bool:
    return bool(_search_key(settings))


def _clean_text(value: object, limit: int) -> str:
    return " ".join(value.split())[:limit] if isinstance(value, str) else ""


def _valid_link(link: object, domains: tuple[str, ...]) -> bool:
    if not isinstance(link, str) or len(link) > _MAX_LINK_LENGTH:
        return False
    if any(ch.isspace() for ch in link):
        return False
    try:
        url = urlsplit(link)
    except ValueError:
        return False
    if (
        url.scheme not in {"http", "https"}
        or not url.hostname
        or url.username is not None
    ):
        return False
    host = url.hostname.rstrip(".")
    return not domains or any(
        host == domain or host.endswith(f".{domain}") for domain in domains
    )


def _search_payload(status: str, sources: list[dict] | None = None) -> str:
    return json.dumps(
        {"tool": WEB_SEARCH_NAME, "status": status, "sources": sources or []},
        ensure_ascii=False,
    )


async def search_web(settings: Config, query: object) -> str:
    key = _search_key(settings)
    if not key:
        return _search_payload("unavailable")
    if not isinstance(query, str) or not (query := " ".join(query.split())):
        return _search_payload("invalid_query")
    if (
        len(query) > _MAX_QUERY_LENGTH
        or key in query
        or (settings.chat_api_key and settings.chat_api_key in query)
    ):
        return _search_payload("invalid_query")
    try:
        async with asyncio.timeout(_TIMEOUT_SECONDS), httpx.AsyncClient() as http:
            response = await http.post(
                f"{settings.minimax_base_url}/v1/coding_plan/search",
                headers={"Authorization": f"Bearer {key}"},
                json={"q": query},
            )
            response.raise_for_status()
            domains = tuple(match.lower() for match in _SITE.findall(query))
            return _parse_search_results(response.json(), domains)
    except (httpx.HTTPError, TimeoutError, ValueError) as error:
        logger.debug("MiniMax 网页搜索失败 ({})", type(error).__name__)
        return _search_payload("unavailable")


def _parse_search_results(payload: object, domains: tuple[str, ...]) -> str:
    if not isinstance(payload, dict):
        return _search_payload("unavailable")
    status = payload.get("base_resp")
    organic = payload.get("organic")
    if not isinstance(status, dict) or status.get("status_code") != 0:
        return _search_payload("unavailable")
    if not isinstance(organic, list):
        return _search_payload("no_results")

    sources = []
    seen = set()
    for item in organic:
        if not isinstance(item, dict):
            continue
        link = item.get("link")
        snippet = _clean_text(item.get("snippet"), 500)
        if not snippet or not _valid_link(link, domains) or link in seen:
            continue
        seen.add(link)
        sources.append(
            {
                "id": len(sources) + 1,
                "url": link,
                "title": _clean_text(item.get("title"), 120),
                "snippet": snippet,
                "date": _clean_text(item.get("date"), 40),
            }
        )
        if len(sources) >= _MAX_RESULTS:
            break
    return _search_payload("ok" if sources else "no_results", sources)


def append_search_sources(
    text: str,
    messages: Sequence[ChatCompletionMessageParam],
) -> str:
    """在模型总结后用工具实际返回的链接解析引用编号。"""
    for message in reversed(messages):
        if message["role"] != "tool" or not isinstance(message["content"], str):
            continue
        try:
            payload = json.loads(message["content"])
        except ValueError:
            continue
        if not isinstance(payload, dict) or payload.get("tool") != WEB_SEARCH_NAME:
            continue
        if payload.get("status") != "ok":
            return text
        sources = payload["sources"]
        cited = dict.fromkeys(int(ref) for ref in _REFERENCE.findall(text))
        selected = [sources[i - 1] for i in cited if 1 <= i <= len(sources)]
        if not selected and any(item["url"] in text for item in sources):
            return text
        label = "来源" if selected else "参考搜索结果"
        links = [
            f"[{item['id']}] {item['title']} {item['url']}"
            for item in (selected or sources[:2])[:_MAX_SOURCES_IN_REPLY]
            if item["url"] not in text
        ]
        return "\n".join((text, "", label, *links)) if links else text
    return text
