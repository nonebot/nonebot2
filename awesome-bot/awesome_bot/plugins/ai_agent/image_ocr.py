"""Read text from QQ images using NapCat's Windows OCR endpoint."""

import asyncio
import re
from base64 import b64decode
from collections.abc import Sequence
from pathlib import PureWindowsPath

from nonebot import get_plugin_config, logger
from nonebot.adapters.onebot.v11 import Bot, MessageEvent, MessageSegment
from nonebot.adapters.onebot.v11.exception import OneBotV11AdapterException
from pydantic import BaseModel, Field

_IMAGE_ID = re.compile(r"[A-Za-z0-9_.+=-]{1,512}")
_MAX_IMAGE_BYTES = 8 * 1024 * 1024
_MAX_BASE64_LENGTH = 4 * ((_MAX_IMAGE_BYTES + 2) // 3)
_MAX_TEXT_CHARS = 2000
_MAX_IMAGES_PER_REPLY = 3


class ImageOCRConfig(BaseModel):
    image_ocr_enabled: bool = True
    image_ocr_timeout_seconds: float = Field(default=4.0, ge=1, le=15)


config = get_plugin_config(ImageOCRConfig)


def attached_images(event: MessageEvent) -> list[MessageSegment]:
    """Use attached images, falling back to the image in an explicit QQ quote."""
    images = [segment for segment in event.original_message if segment.type == "image"]
    if images or event.reply is None:
        return images
    return [segment for segment in event.reply.message if segment.type == "image"]


def image_file_id(segment: MessageSegment) -> str | None:
    for name in ("file_id", "file"):
        value = segment.data.get(name)
        if (
            isinstance(value, str)
            and _IMAGE_ID.fullmatch(value)
            and value not in {".", ".."}
        ):
            return value
    return None


def _ocr_input(info: object) -> str | None:
    if not isinstance(info, dict):
        return None
    size = str(info.get("file_size", ""))
    if size.isdecimal() and int(size) > _MAX_IMAGE_BYTES:
        return None

    # 这个路径来自 NapCat 的 get_image，交回同一 NapCat 读取。
    path = info.get("file")
    if isinstance(path, str) and re.match(r"^[A-Za-z]:[\\/]", path):
        return str(PureWindowsPath(path))

    encoded = info.get("base64")
    if (
        isinstance(encoded, str)
        and 0 < len(encoded) <= _MAX_BASE64_LENGTH
        and 0 < len(b64decode(encoded, validate=True)) <= _MAX_IMAGE_BYTES
    ):
        return f"base64://{encoded}"
    return None


def _ocr_text(result: object) -> str | None:
    rows = result.get("texts") if isinstance(result, dict) else result
    if not isinstance(rows, list):
        return None
    lines = []
    remaining = _MAX_TEXT_CHARS
    for row in rows:
        text = row.get("text") if isinstance(row, dict) else None
        if isinstance(text, str) and (text := text.strip()):
            lines.append(text[:remaining])
            remaining -= len(lines[-1]) + 1
            if remaining <= 0:
                break
    return "\n".join(lines)


async def _read_text(bot: Bot, file_id: str) -> str | None:
    info = await bot.get_image(file=file_id)
    if not (source := _ocr_input(info)):
        return None
    return _ocr_text(await bot.call_api("ocr_image", image=source))


async def recognize_image_text(bot: Bot, image: MessageSegment) -> str | None:
    if not config.image_ocr_enabled or not (file_id := image_file_id(image)):
        return None
    try:
        return await asyncio.wait_for(
            _read_text(bot, file_id),
            timeout=config.image_ocr_timeout_seconds,
        )
    except (OneBotV11AdapterException, ValueError, asyncio.TimeoutError) as exc:
        logger.debug("图片 OCR 未完成 ({})", type(exc).__name__)
        return None


async def collect_image_text(
    bot: Bot,
    events: Sequence[MessageEvent],
) -> dict[int, str]:
    """优先识别本批最近的图片，按消息 ID 归并文字以保留原发言归属。"""
    if not config.image_ocr_enabled:
        return {}
    targets = [
        (event.message_id, number, image)
        for event in reversed(events)
        for number, image in enumerate(
            attached_images(event)[:_MAX_IMAGES_PER_REPLY], 1
        )
    ][:_MAX_IMAGES_PER_REPLY]
    text = await asyncio.gather(
        *(recognize_image_text(bot, image) for _, _, image in targets),
    )
    notes: dict[int, list[str]] = {}
    for (message_id, number, _), content in zip(targets, text, strict=True):
        if content:
            line = f"[第 {number} 张图片 OCR]\n{content}"
            notes.setdefault(message_id, []).append(line)
    return {message_id: "\n".join(lines) for message_id, lines in notes.items()}
