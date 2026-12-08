"""由 Muse 维护的小黎角色经历，按机器人账号共享。"""

import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from nonebot import get_driver, get_plugin_config, logger
from nonebot.adapters.onebot.v11 import MessageEvent, PrivateMessageEvent
from openai.types.chat import ChatCompletionFunctionToolParam
from pydantic import BaseModel, Field


class MuseConfig(BaseModel):
    muse_api_url: str = "http://127.0.0.1:8000"
    muse_api_token: str = ""
    muse_auto_life_enabled: bool = False
    xiaoli_trusted_qq_users: set[str] = Field(default_factory=set)


config = get_plugin_config(MuseConfig)
BEIJING_TIME = timezone(timedelta(hours=8))
TOPICS = ["家庭", "朋友", "学校", "工作", "感情", "旅行", "日常"]
PERSONA_TOOL_NAMES = {"recall_life", "remember_life"}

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
) -> list[ChatCompletionFunctionToolParam]:
    if not config.muse_api_token or not can_share_personal_details(event):
        return []
    if is_admin_private(event):
        return PERSONA_TOOLS
    return [tool for tool in PERSONA_TOOLS if tool["function"]["name"] == "recall_life"]


async def use_persona_memory(
    name: str,
    arguments: dict[str, Any],
    event: MessageEvent,
    operation: str,
) -> str:
    # 工具执行时再次核对会话权限，避免模型自行调用未开放的读写操作。
    if name not in PERSONA_TOOL_NAMES or not can_share_personal_details(event):
        return '{"status":"unavailable"}'
    if name == "remember_life" and not is_admin_private(event):
        return '{"status":"unavailable"}'
    if name == "recall_life":
        suffix = "/search"
        payload = arguments
    else:
        suffix = ""
        source = f"{event.message_type}:{event.user_id}:{event.time}:{event.message_id}"
        event_day = datetime.fromtimestamp(event.time, BEIJING_TIME).date()
        payload = {
            **arguments,
            "on_date": event_day.isoformat(),
            # 同一条消息中的同一次写入沿用请求 ID，便于 Muse 对重试去重。
            "request_id": hashlib.sha256(f"{source}:{operation}".encode()).hexdigest(),
        }

    try:
        result = await request_life(str(event.self_id), suffix, payload)
        return json.dumps(result, ensure_ascii=False)
    except (httpx.HTTPError, ValueError) as error:
        logger.warning("小黎生活记忆调用失败 {} {}", name, type(error).__name__)
        return '{"error":"生活记忆暂时不可用，本次操作未确认。"}'


async def request_life(
    persona_id: str,
    suffix: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    async with httpx.AsyncClient(
        base_url=config.muse_api_url.rstrip("/"),
        headers={"Authorization": f"Bearer {config.muse_api_token}"},
        timeout=3,
    ) as http:
        endpoint = f"/v1/personas/xiaoli/{persona_id}/memories{suffix}"
        response = await http.post(endpoint, json=payload)
        response.raise_for_status()
        return response.json()
