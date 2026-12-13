"""由 Muse 维护的小黎角色经历，按机器人账号共享。"""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any

import httpx
from nonebot import get_driver, get_plugin_config, logger
from nonebot.adapters.onebot.v11 import MessageEvent, PrivateMessageEvent
from pydantic import BaseModel, Field

from .agent import persist_life_event
from .muse_life import LifeEvent

if TYPE_CHECKING:
    from openai.types.chat import ChatCompletionFunctionToolParam

    from .muse_life import MuseLifeClient


class MuseConfig(BaseModel):
    muse_api_url: str = "http://127.0.0.1:8000"
    muse_api_token: str = ""
    muse_auto_life_enabled: bool = False
    muse_life_events_enabled: bool = True
    xiaoli_trusted_qq_users: set[str] = Field(default_factory=set)


config = get_plugin_config(MuseConfig)
BEIJING_TIME = timezone(timedelta(hours=8))
TOPICS = ["家庭", "朋友", "学校", "工作", "感情", "旅行", "日常"]
PERSONA_TOOL_NAMES = {"recall_life", "recall_public_life", "remember_life"}


def life_client() -> MuseLifeClient:
    from .muse_life import MuseLifeClient

    return MuseLifeClient(config.muse_api_url, config.muse_api_token)


def life_events_enabled() -> bool:
    return bool(getattr(config, "muse_life_events_enabled", True))


def _event_start(arguments: dict[str, Any]) -> datetime:
    key = "planned_start" if arguments.get("state") == "planned" else "actual_start"
    start = datetime.fromisoformat(str(arguments[key]))
    if start.utcoffset() is None:
        raise ValueError("事件开始时间缺少时区")
    return start


PUBLIC_LIFE_TOOL: ChatCompletionFunctionToolParam = {
    "type": "function",
    "function": {
        "name": "recall_public_life",
        "description": "仅检索小黎可公开的生活事件，不返回私人经历或他人画像。",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "maxLength": 120},
                "on_date": {"type": "string", "description": "北京时间 YYYY-MM-DD"},
            },
            "additionalProperties": False,
        },
    },
}

PERSONA_TOOLS: list[ChatCompletionFunctionToolParam] = [
    {
        "type": "function",
        "function": {
            "name": "recall_life",
            "description": (
                "查小黎自己的往事或当天的活动。查询可用人名、地点或简短事件词，"
                "也可按话题和日期查。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "maxLength": 120},
                    "topic": {"type": "string", "enum": TOPICS},
                    "on_date": {"type": "string", "description": "北京时间 YYYY-MM-DD"},
                },
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "remember_life",
            "description": (
                "记录小黎认真定下的自己的安排，或以后有理由回想的一段角色经历。"
                "日常小事可以略过。计划和完成按实际状态保存。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "maxLength": 60},
                    "content": {"type": "string", "maxLength": 420},
                    "topics": {
                        "type": "array",
                        "items": {"type": "string", "enum": TOPICS},
                        "minItems": 1,
                        "maxItems": 3,
                    },
                    "state": {"type": "string", "enum": ["planned", "done"]},
                    "planned_start": {
                        "type": "string",
                        "description": "计划开始的北京时间，含 +08:00；planned 必填",
                    },
                    "planned_end": {
                        "type": "string",
                        "description": "计划结束的北京时间，含 +08:00；planned 必填",
                    },
                    "actual_start": {
                        "type": "string",
                        "description": "实际开始的北京时间，含 +08:00；done 必填",
                    },
                    "actual_end": {
                        "type": "string",
                        "description": "实际结束的北京时间，含 +08:00；done 必填",
                    },
                },
                "required": ["title", "content", "topics", "state"],
                "additionalProperties": False,
            },
        },
    },
]


def can_share_personal_details(event: MessageEvent) -> bool:
    return (
        isinstance(event, PrivateMessageEvent)
        and event.sub_type == "friend"
        and str(event.user_id) in config.xiaoli_trusted_qq_users
    )


def is_admin_message(event: MessageEvent) -> bool:
    return (
        event.user_id != event.self_id
        and str(event.user_id) in get_driver().config.superusers
    )


def is_admin_private(event: MessageEvent) -> bool:
    return (
        isinstance(event, PrivateMessageEvent)
        and event.sub_type == "friend"
        and is_admin_message(event)
    )


def available_persona_tools(
    event: MessageEvent,
    *,
    public_life: bool = False,
) -> list[ChatCompletionFunctionToolParam]:
    if not config.muse_api_token:
        return []
    if not can_share_personal_details(event):
        return [PUBLIC_LIFE_TOOL] if public_life and life_events_enabled() else []
    if is_admin_private(event):
        return PERSONA_TOOLS
    return [tool for tool in PERSONA_TOOLS if tool["function"]["name"] == "recall_life"]


async def _query_new_events(
    arguments: dict[str, Any], event: MessageEvent, *, trusted: bool
) -> dict[str, Any]:
    from .agent import LifeLookup, recall_life_events

    date_text = arguments.get("on_date")
    on_date = date.fromisoformat(date_text) if isinstance(date_text, str) else None
    lookup = LifeLookup(query=str(arguments.get("query") or ""), on_date=on_date)
    events = await recall_life_events(
        life_client(), str(event.self_id), lookup, trusted=trusted
    )
    return {
        "skill": "xiaoli-life",
        "skill_version": events.skill_version,
        "memories": [item.model_dump(mode="json") for item in events.events],
    }


async def use_persona_memory(
    name: str,
    arguments: dict[str, Any],
    event: MessageEvent,
    operation: str,
) -> str:
    # 工具执行时再次核对会话权限，避免模型自行调用未开放的读写操作。
    public_allowed = (
        name == "recall_public_life"
        and bool(config.muse_api_token)
        and life_events_enabled()
    )
    private_allowed = (
        name in {"recall_life", "remember_life"}
        and can_share_personal_details(event)
        and (name != "remember_life" or is_admin_private(event))
    )
    if not (public_allowed or private_allowed):
        return '{"status":"unavailable"}'
    try:
        if public_allowed:
            result = await _query_new_events(arguments, event, trusted=False)
        elif name == "recall_life":
            result = await _query_new_events(arguments, event, trusted=True)
        else:
            source = (
                f"{event.message_type}:{event.user_id}:{event.time}:{event.message_id}"
            )
            request_id = hashlib.sha256(f"{source}:{operation}".encode()).hexdigest()
            start = _event_start(arguments)
            event_data = LifeEvent.model_validate(
                {
                    **{
                        key: arguments[key]
                        for key in (
                            "title",
                            "content",
                            "state",
                            "planned_start",
                            "planned_end",
                            "actual_start",
                            "actual_end",
                        )
                        if key in arguments
                    },
                    "kind": "other",
                    "on_date": start.astimezone(BEIJING_TIME).date(),
                    "source": "tool",
                    "visibility": "trusted",
                }
            )
            persona_id = str(event.self_id)
            client = life_client()
            event_id = "legacy-" + hashlib.sha256(request_id.encode()).hexdigest()[:24]
            saved = await persist_life_event(client, persona_id, event_id, event_data)
            skill = await client.skill(persona_id)
            result = {
                "event": saved.model_dump(mode="json"),
                "skill_version": skill.version,
            }
        return json.dumps(result, ensure_ascii=False)
    except (httpx.HTTPError, ValueError, KeyError) as error:
        logger.warning("小黎生活记忆调用失败 {} {}", name, type(error).__name__)
        return json.dumps(
            {"error": "生活事件未保存；需要有依据的起止时间及有效字段，或稍后重试。"},
            ensure_ascii=False,
        )


async def request_life(
    persona_id: str,
    suffix: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """Adapt scheduled-life records to Muse events without using legacy URLs."""
    client = life_client()
    if suffix == "/search":
        request_id = payload.get("request_id")
        on_date = payload.get("on_date")
        result = await client.search_events(
            persona_id,
            on_date=date.fromisoformat(on_date) if on_date else None,
            event_id=str(request_id) if request_id else None,
            limit=20,
        )
        if request_id and not result.events:
            legacy_id = (
                "legacy-" + hashlib.sha256(str(request_id).encode()).hexdigest()[:24]
            )
            result = await client.search_events(persona_id, event_id=legacy_id, limit=1)
        return {
            "memories": [item.model_dump(mode="json") for item in result.events],
            "skill_version": result.skill_version,
        }
    if suffix:
        raise ValueError("未知人物事件操作")
    request_id = str(payload["request_id"])
    start_key = "planned_start" if payload["state"] == "planned" else "recorded_at"
    start = datetime.fromisoformat(str(payload[start_key]))
    if start.utcoffset() is None:
        raise ValueError("事件时间缺少时区")
    data = {
        "title": payload["title"],
        "content": payload["content"],
        "kind": "plan" if payload["state"] == "planned" else "note",
        "state": payload["state"],
        "on_date": start.astimezone(BEIJING_TIME).date(),
        "source": "autonomous",
        "visibility": "trusted",
    }
    if payload["state"] == "planned":
        data.update(
            planned_start=payload["planned_start"],
            planned_end=payload["planned_end"],
        )
    else:
        # A note records this instant without inventing the activity's duration.
        data.update(actual_start=start, actual_end=start)
    event = LifeEvent.model_validate(data)
    event_id = "legacy-" + hashlib.sha256(request_id.encode()).hexdigest()[:24]
    saved = await persist_life_event(client, persona_id, event_id, event)
    skill = await client.skill(persona_id)
    return {"memory": saved.model_dump(mode="json"), "skill_version": skill.version}
