"""收发消息统一入库：两个入口，共用私聊／群聊保存函数。"""

import json
import time
from typing import Any, Literal

from nonebot import logger
from nonebot.adapters import Bot as BaseBot
from nonebot.adapters.onebot.v11 import (
    Bot,
    Event,
    Message,
    MessageEvent,
    MessageSegment,
)
from nonebot.compat import model_dump
from nonebot.message import event_preprocessor

from ..chroma.messages import upsert_message
from ..redis.messages import update_recent_messages
from ..schemas import ConversationScope
from .connection import mysql_pool
from .conversations import get_or_create_conversation


async def save_private_message(data: dict[str, Any]) -> tuple[int, int]:
    """保存一条私聊，peer_id 始终是对方，user_id 始终是实际发送者。"""
    peer_id = str(data["peer_id"])
    conversation_id = await get_or_create_conversation(
        self_id=str(data["self_id"]),
        message_type="private",
        user_id=peer_id,
    )
    return await _save_message(data, conversation_id, "private", peer_id)


async def save_group_message(data: dict[str, Any]) -> tuple[int, int]:
    """保存一条群消息；全群成员及机器人共用同一个会话。"""
    group_id = str(data["group_id"])
    conversation_id = await get_or_create_conversation(
        self_id=str(data["self_id"]),
        message_type="group",
        group_id=group_id,
    )
    return await _save_message(data, conversation_id, "group", group_id)


async def _save_message(
    data: dict[str, Any],
    conversation_id: int,
    message_type: Literal["private", "group"],
    target_id: str,
) -> tuple[int, int]:
    """共用字段与 SQL，避免收到／发出、私聊／群聊重复编写保存逻辑。"""
    content = data["message"]
    # OneBot JSON 消息段是字典，需先转成适配器的 MessageSegment。
    if isinstance(content, list):
        message = Message(
            MessageSegment(**item) if isinstance(item, dict) else item
            for item in content
        )
    else:
        message = Message(content)
    reply_id = next(
        (int(seg.data["id"]) for seg in message if seg.type == "reply"),
        None,
    )
    stored_segments = []
    for seg in message:
        fields = seg.data
        if seg.type == "record" and str(fields.get("file", "")).startswith("base64://"):
            # get_msg 失败时发送回调可能只有内联语音，数据库只留消息段。
            fields = {key: value for key, value in fields.items() if key != "file"}
        stored_segments.append({"type": seg.type, "data": fields})
    values: dict[str, Any] = {
        "conversation_id": conversation_id,
        "self_id": str(data["self_id"]),
        "message_type": message_type,
        "message_id": int(data["message_id"]),
        "user_id": str(data["user_id"]),
        "time": int(data["time"]),
        "post_type": data.get("post_type"),
        "sub_type": data.get("sub_type"),
        "message": json.dumps(stored_segments, ensure_ascii=False),
        "raw_message": data.get("raw_message"),
        "font": data.get("font"),
        "sender": json.dumps(data["sender"], ensure_ascii=False)
        if data.get("sender") is not None
        else None,
        "direction": data["direction"],
        "text_content": message.extract_plain_text(),
        "raw_event": json.dumps(data["raw_event"], ensure_ascii=False)
        if data.get("raw_event") is not None
        else None,
        "reply_to_message_id": reply_id,
    }
    if message_type == "private":
        table = "private_messages"
        values["peer_id"] = target_id
    else:
        table = "group_messages"
        values["group_id"] = target_id
        values["anonymous"] = (
            json.dumps(data["anonymous"], ensure_ascii=False)
            if data.get("anonymous") is not None
            else None
        )

    # 表名、列名仅来自上面的固定代码；消息内容全部使用绑定参数。
    columns = ", ".join(f"`{name}`" for name in values)
    placeholders = ", ".join(f":{name}" for name in values)
    async with mysql_pool.transaction():
        await mysql_pool.execute(
            query=f"""
                INSERT INTO {table} ({columns}) VALUES ({placeholders})
                ON DUPLICATE KEY UPDATE
                    sender = COALESCE(VALUES(sender), sender),
                    font = COALESCE(VALUES(font), font),
                    raw_message = COALESCE(VALUES(raw_message), raw_message),
                    raw_event = COALESCE(VALUES(raw_event), raw_event),
                    post_type = COALESCE(VALUES(post_type), post_type),
                    sub_type = COALESCE(VALUES(sub_type), sub_type)
            """,
            values=values,
        )
        record_id = await mysql_pool.fetch_val(
            query=f"SELECT id FROM {table} WHERE conversation_id = :conversation_id AND message_id = :message_id",
            values={
                "conversation_id": conversation_id,
                "message_id": values["message_id"],
            },
        )
    if record_id is None:
        raise RuntimeError("消息保存后未找到内部 ID")
    record_id = int(record_id)

    scope = ConversationScope(
        self_id=values["self_id"],
        conversation_id=conversation_id,
        message_type=message_type,
    )
    await update_recent_messages(scope, target_id, record_id)

    # SQL 已提交；向量失败不能把发送成功或 SQL 成功误判为失败。
    try:
        indexed = await upsert_message(
            scope=scope,
            message_record_id=record_id,
            content=values["text_content"],
            user_id=values["user_id"],
            time=values["time"],
        )
        if indexed:
            logger.debug(
                f"消息向量索引成功：{message_type}/{record_id} ({data['direction']})"
            )
    except Exception:
        logger.exception(
            f"消息已存入 MySQL，但向量索引失败：{message_type}/{record_id}"
        )
    return conversation_id, record_id


async def save_message(data: dict[str, Any]) -> tuple[int, int]:
    """统一分流；发送和接收入口都调用这里。"""
    if data.get("message_type") == "private":
        return await save_private_message(data)
    if data.get("message_type") == "group":
        return await save_group_message(data)
    raise ValueError("不支持的消息类型")


@event_preprocessor
async def handle_message(event: Event):
    """收集上报消息，不要求 @机器人；心跳、通知等不入消息表。"""
    if event.post_type not in {"message", "message_sent"}:
        return
    try:
        data = model_dump(event)
        if isinstance(event, MessageEvent):
            data["message"] = [
                {"type": seg.type, "data": seg.data} for seg in event.original_message
            ]
        for key in ("original_message", "to_me", "reply"):
            data.pop(key, None)
        if data.get("message_type") not in {"private", "group"}:
            return
        data["raw_event"] = data.copy()
        outgoing = str(data["user_id"]) == str(event.self_id)
        data["direction"] = "outgoing" if outgoing else "incoming"
        if data["message_type"] == "private":
            peer_id = data.get("target_id") if outgoing else data["user_id"]
            if peer_id is None:
                raise ValueError("自发私聊事件缺少 target_id，不能确定接收方")
            data["peer_id"] = str(peer_id)
        await save_message(data)
    except Exception:
        logger.exception("收到的消息保存失败")


@Bot.on_called_api
async def handle_sent_message(
    bot: BaseBot,
    exception: Exception | None,
    api: str,
    data: dict[str, Any],
    result: Any,
):
    """发送成功入口：不是另一个保存函数，仍调用统一的 save_message。"""
    if not isinstance(bot, Bot) or exception is not None:
        return
    if api not in {"send_msg", "send_private_msg", "send_group_msg"}:
        return
    try:
        if not isinstance(result, dict) or result.get("message_id") is None:
            raise ValueError("发送响应中缺少 message_id")
        if api == "send_private_msg":
            kind = "private"
        elif api == "send_group_msg":
            kind = "group"
        else:
            kind = data.get("message_type") or (
                "group" if data.get("group_id") is not None else "private"
            )
        target = data["group_id" if kind == "group" else "user_id"]
        sent_time = int(time.time())
        detail = {}
        try:
            # get_msg 也经过 hook，但会被上面的接口筛选立即排除。
            detail = await bot.get_msg(message_id=result["message_id"])
            if not isinstance(detail, dict):
                detail = {}
        except Exception:
            logger.warning("获取已发送消息详情失败，仍保存已知的发送信息")

        content = detail.get("message")
        if content is None:
            content = data["message"]
            if isinstance(content, str) and data.get("auto_escape"):
                content = MessageSegment.text(content)
        record = {
            **detail,
            "self_id": str(bot.self_id),
            "user_id": str(bot.self_id),
            "message_type": kind,
            "message_id": result["message_id"],
            "message": content,
            "direction": "outgoing",
            "time": detail.get("time") if detail.get("time") is not None else sent_time,
            # 查询结果不伪装成收到的原始事件。
            "post_type": None,
            "raw_event": None,
            "sender": detail.get("sender") or {"user_id": int(bot.self_id)},
            "anonymous": detail.get("anonymous"),
        }
        record["group_id" if kind == "group" else "peer_id"] = str(target)
        await save_message(record)
    except Exception:
        # 已发送成功后，存储失败应单独报错，不应导致上层重发 QQ 消息。
        logger.exception("机器人消息已发送成功，但保存失败")
