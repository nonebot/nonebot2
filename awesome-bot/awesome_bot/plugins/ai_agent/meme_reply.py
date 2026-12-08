"""Use the installed meme generator as a reply option for 小黎."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import TYPE_CHECKING

import httpx
from nonebot import logger, require
from nonebot.adapters.onebot.v11 import GroupMessageEvent, MessageSegment

if TYPE_CHECKING:
    from meme_generator import Meme
    from nonebot.adapters.onebot.v11 import MessageEvent
    from nonebot_plugin_memes.manager import MemeManager

MEME_CAPTION_LIMIT = 24
_MAX_AVATAR_BYTES = 1024 * 1024
_MAX_MEME_BYTES = 3 * 1024 * 1024
_AVATAR_TIMEOUT_SECONDS = 2.5
_AVATAR_URL = "https://q1.qlogo.cn/g"


@dataclass(frozen=True)
class MemeSticker:
    key: str
    label: str
    avatar_id: int | None = None


def _manager() -> MemeManager:
    require("nonebot_plugin_memes")
    from nonebot_plugin_memes.manager import meme_manager

    return meme_manager


def _scene_key(event: MessageEvent) -> str:
    # 表情包插件对 OneBot 的开关按机器人和会话保存，群内全体成员共享。
    peer = event.group_id if isinstance(event, GroupMessageEvent) else event.user_id
    return f"QQClient_{event.self_id}_{peer}"


def meme_stickers(event: MessageEvent) -> dict[str, MemeSticker]:
    choices = {
        "meme_raise_sign": MemeSticker("raise_sign", "举牌，配一句短话"),
        "meme_praise": MemeSticker("praise", "表扬，配一句具体的夸奖"),
        "meme_good_news": MemeSticker("good_news", "喜报，配一句要庆祝的小事"),
        "meme_petpet_self": MemeSticker("petpet", "摸摸自己的头像", event.self_id),
    }
    if event.user_id > 0 and not (
        isinstance(event, GroupMessageEvent) and event.anonymous is not None
    ):
        choices["meme_petpet_sender"] = MemeSticker(
            "petpet",
            "摸摸眼前这位说话人的头像",
            event.user_id,
        )
    try:
        manager = _manager()
    except (ImportError, RuntimeError):
        return {}
    scene = _scene_key(event)
    return {
        name: sticker
        for name, sticker in choices.items()
        if manager.get_meme(sticker.key) is not None
        and manager.check(scene, sticker.key)
    }


async def _avatar(qq: int) -> bytes | None:
    params = {"b": "qq", "nk": str(qq), "s": "100"}
    data = bytearray()
    async with (
        httpx.AsyncClient(timeout=_AVATAR_TIMEOUT_SECONDS) as client,
        client.stream("GET", _AVATAR_URL, params=params) as response,
    ):
        response.raise_for_status()
        async for chunk in response.aiter_bytes():
            data.extend(chunk)
            if len(data) > _MAX_AVATAR_BYTES:
                return None
    return bytes(data) or None


def _render(meme: Meme, caption: str, avatar: bytes | None) -> bytes | None:
    from meme_generator import Image

    images = [Image("QQ avatar", avatar)] if avatar is not None else []
    result = meme.generate(images, [caption] if caption else [], {})
    if isinstance(result, bytes) and 0 < len(result) <= _MAX_MEME_BYTES:
        return result
    return None


async def render_meme_sticker(
    sticker: MemeSticker,
    caption: object,
    *,
    event: MessageEvent,
) -> MessageSegment | None:
    text = " ".join(caption.split()) if isinstance(caption, str) else ""
    if sticker.avatar_id is None and not 0 < len(text) <= MEME_CAPTION_LIMIT:
        return None
    try:
        manager = _manager()
        meme = manager.get_meme(sticker.key)
        if meme is None or not manager.check(_scene_key(event), sticker.key):
            return None
        avatar = None
        if sticker.avatar_id is not None:
            avatar = await asyncio.wait_for(
                _avatar(sticker.avatar_id),
                timeout=_AVATAR_TIMEOUT_SECONDS,
            )
            if avatar is None:
                return None
            text = ""
        result = await asyncio.to_thread(_render, meme, text, avatar)
    except (
        ImportError,
        RuntimeError,
        OSError,
        ValueError,
        asyncio.TimeoutError,
        httpx.HTTPError,
    ) as exc:
        logger.debug("表情包生成未完成 ({})", type(exc).__name__)
        return None
    return MessageSegment.image(result) if result is not None else None
