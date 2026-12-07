"""由 Muse 维护的小黎角色经历，按机器人账号共享。"""

import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from nonebot import get_plugin_config, logger
from nonebot.adapters.onebot.v11 import GroupMessageEvent, MessageEvent
from openai.types.chat import ChatCompletionToolUnionParam
from pydantic import BaseModel


class MuseConfig(BaseModel):
    muse_api_url: str = "http://127.0.0.1:8000"
    muse_api_token: str = ""


config = get_plugin_config(MuseConfig)
_BEIJING_TIME = timezone(timedelta(hours=8))
_TOPICS = ["家庭", "朋友", "学校", "工作", "感情", "旅行", "日常"]
PERSONA_TOOL_NAMES = {"recall_life", "remember_life"}

PERSONA_TOOLS: list[ChatCompletionToolUnionParam] = [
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
                    "topic": {"type": "string", "enum": _TOPICS},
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
                "追加小黎今天已在角色生活中发生的事，保存后才作为经历讲述。"
                "内容只写角色的生活，真实账号、真实联系人和计划不在此记录。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "maxLength": 60},
                    "content": {"type": "string", "maxLength": 420},
                    "topics": {
                        "type": "array",
                        "items": {"type": "string", "enum": _TOPICS},
                        "minItems": 1,
                        "maxItems": 3,
                    },
                },
                "required": ["title", "content", "topics"],
                "additionalProperties": False,
            },
        },
    },
]


async def use_persona_memory(
    name: str,
    arguments: dict[str, Any],
    event: MessageEvent,
    operation: str,
) -> str:
    endpoint = f"/v1/personas/xiaoli/{event.self_id}/memories"
    if name == "recall_life":
        endpoint += "/search"
        payload = arguments
    else:
        target = (
            event.group_id if isinstance(event, GroupMessageEvent) else event.user_id
        )
        source = f"{event.message_type}:{target}:{event.time}:{event.message_id}"
        event_day = datetime.fromtimestamp(event.time, _BEIJING_TIME).date()
        payload = {
            **arguments,
            "on_date": event_day.isoformat(),
            "request_id": hashlib.sha256(f"{source}:{operation}".encode()).hexdigest(),
        }

    try:
        async with httpx.AsyncClient(
            base_url=config.muse_api_url.rstrip("/"),
            headers={"Authorization": f"Bearer {config.muse_api_token}"},
            timeout=3,
        ) as http:
            response = await http.post(endpoint, json=payload)
            response.raise_for_status()
            return json.dumps(response.json(), ensure_ascii=False)
    except (httpx.HTTPError, ValueError) as error:
        logger.warning("小黎生活记忆调用失败 {} {}", name, type(error).__name__)
        return '{"error":"生活记忆暂时不可用，本次操作未确认。"}'
