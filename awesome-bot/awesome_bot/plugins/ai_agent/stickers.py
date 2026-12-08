"""OneBot 表情标签和供模型选择的表情。"""

from __future__ import annotations

import asyncio
import re
from collections import OrderedDict
from pathlib import Path
from typing import TYPE_CHECKING

from nonebot.adapters.onebot.v11 import MessageSegment

from .meme_reply import (
    MEME_CAPTION_LIMIT,
    MemeSticker,
    meme_stickers,
    render_meme_sticker,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from nonebot.adapters.onebot.v11 import MessageEvent
    from openai.types.chat import ChatCompletionToolUnionParam

STICKER_TOOL_NAME = "select_sticker"
Sticker = int | Path | MemeSticker
# Labels for the small selection of QQ reactions offered by the sending tool.
_SEND_FACE_LABELS = {
    99: "鼓掌",
    182: "笑哭",
    201: "点赞",
    222: "抱抱",
    264: "捂脸",
    319: "比心",
}
_DIRECTORY = Path(__file__).resolve().parents[3] / "data" / "stickers"
_EXTENSIONS = {".png", ".gif", ".jpg", ".jpeg", ".webp"}
_SAFE_NAME = re.compile(r"[\w-]{1,32}")
_MEDIA_ID = re.compile(r"[A-Za-z0-9_.+=-]{1,512}")
_FACE_ID = re.compile(r"[0-9]{1,6}")
_VISUAL_TYPES = frozenset({"image", "mface", "face", "video"})
_MAX_LOCAL_STICKERS = 24
_MAX_BYTES = 3 * 1024 * 1024
_DESCRIPTION_CACHE_SIZE = 128
_recent_descriptions: OrderedDict[tuple[str, str], str] = OrderedDict()
_GENERIC_LABELS = {"图片", "表情", "表情包", "动画表情", "动态表情", "动态图片", "GIF"}
_STICKER_INVITATION = re.compile(
    r"^(?:小黎[，、,：:\s]*)?(?:你\s*)?(?:能不能|可不可以|可以|能|请|要不)?\s*"
    r"(?:(?:给我|帮我)\s*)?(?:制作|生成|做|发|来|整)"
    r"[^。！？!?\n]{0,12}(?:表情包|表情(?!感)|动图)"
)
_GROUP_STICKER = re.compile(
    r"(?:^|[ \t])<STICKER:([\w-]{1,32})"
    rf"(?:\|([^<>|\r\n]{{1,{MEME_CAPTION_LIMIT}}}))?>[ \t]*$"
)


def is_sticker_invitation(text: str) -> bool:
    return _STICKER_INVITATION.match(text.lstrip()) is not None


def is_sticker(kind: str, data: dict) -> bool:
    return kind == "mface" or (
        kind == "image"
        and (
            bool(data.get("emoji_id"))
            or str(data.get("sub_type")) in {"1", "7"}
            or str(data.get("file", "")).lower().endswith(".gif")
        )
    )


def is_sticker_reaction(segments: Sequence[MessageSegment]) -> bool:
    content = [
        segment
        for segment in segments
        if segment.type != "text" or segment.data.get("text", "").strip()
    ]
    return bool(content) and all(
        segment.type == "face" or is_sticker(segment.type, segment.data)
        for segment in content
    )


def _summary(data: dict) -> str:
    summary = " ".join(str(data.get("summary") or "").split()).strip("[]【】")[:40]
    return "" if summary in _GENERIC_LABELS else summary


def _native_face_label(data: dict) -> str:
    raw = data.get("raw")
    embedded = raw.get("faceText") if isinstance(raw, dict) else None
    for value in (embedded, data.get("faceText")):
        if isinstance(value, str) and (
            name := " ".join(value.split()).strip("[]【】/ ")
        ):
            return name[:40]
    return ""


def visual_segments(event: MessageEvent) -> list[MessageSegment]:
    images = [
        segment for segment in event.original_message if segment.type in _VISUAL_TYPES
    ]
    if images or event.reply is None:
        return images
    return [segment for segment in event.reply.message if segment.type in _VISUAL_TYPES]


def native_face_id(data: dict) -> str | None:
    number = str(data.get("id", ""))
    return number if _FACE_ID.fullmatch(number) else None


def _media_key(self_id: str, kind: str, data: dict) -> tuple[str, str] | None:
    if kind == "face":
        number = native_face_id(data)
        return (self_id, f"face:{number}") if number is not None else None
    for field in ("file_id", "emoji_id", "file"):
        identifier = data.get(field)
        if isinstance(identifier, str) and _MEDIA_ID.fullmatch(identifier):
            return self_id, f"{kind}:{identifier}"
    return None


def cached_sticker_description(self_id: str, kind: str, data: dict) -> str | None:
    key = _media_key(self_id, kind, data)
    return _recent_descriptions.get(key) if key is not None else None


def remember_sticker_description(
    self_id: str,
    kind: str,
    data: dict,
    description: str,
) -> None:
    if key := _media_key(self_id, kind, data):
        _recent_descriptions[key] = description
        if len(_recent_descriptions) > _DESCRIPTION_CACHE_SIZE:
            _recent_descriptions.popitem(last=False)


def split_group_sticker(text: str) -> tuple[str, str | None, str | None]:
    match = _GROUP_STICKER.search(text)
    if match is None:
        return text, None, None
    return text[: match.start()].rstrip(), match[1], match[2]


def media_hint(kind: str, data: dict) -> str:
    """从 OneBot 元数据取标签，普通图片没有视觉描述。"""
    if kind == "face":
        name = _native_face_label(data)
        return f"[QQ表情：{name}]" if name else "[QQ表情]"
    if kind == "video":
        return "[视频]"
    if kind not in {"mface", "image"}:
        return ""
    summary = _summary(data)
    if is_sticker(kind, data):
        return f"[表情包：{summary}]" if summary else "[表情包]"
    return "[图片]"


def media_hints(segments: Sequence[MessageSegment]) -> str:
    return "".join(media_hint(segment.type, segment.data) for segment in segments)


def sticker_catalog(
    directory: Path = _DIRECTORY,
    *,
    event: MessageEvent | None = None,
) -> dict[str, Sticker]:
    catalog: dict[str, Sticker] = {f"qq_{face}": face for face in _SEND_FACE_LABELS}
    if event is not None:
        catalog.update(meme_stickers(event))
    max_size = len(catalog) + _MAX_LOCAL_STICKERS
    try:
        root = directory.resolve()
        images = sorted(root.iterdir())
    except OSError:
        return catalog
    for path in images:
        if len(catalog) >= max_size:
            break
        if (
            path.suffix.casefold() in _EXTENSIONS
            and _SAFE_NAME.fullmatch(path.stem)
            and path.stem not in catalog
            and not path.is_symlink()
            and path.is_file()
            and path.resolve().parent == root
        ):
            catalog[path.stem] = path
    return catalog


def sticker_tool(catalog: dict[str, Sticker]) -> ChatCompletionToolUnionParam:
    labels = []
    for key, value in catalog.items():
        if isinstance(value, int):
            labels.append(f"{key}（{_SEND_FACE_LABELS[value]}）")
        elif isinstance(value, MemeSticker):
            labels.append(f"{key}（现场制作，{value.label}）")
        else:
            labels.append(key)
    return {
        "type": "function",
        "function": {
            "name": STICKER_TOOL_NAME,
            "description": (
                "聊天时想用表情接梗、分享开心或安慰人，可以直接选择一个表情。"
                "需要时可以自己用模板做一张；对方直接请你制作时也能用。"
                "按相处方式和当前语境判断，可以配一句话，也可以只发表情。"
                "发举牌、表扬或喜报时，用自己的口吻写短字，适当开小玩笑。"
                f"候选：{'、'.join(labels)}。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "id": {"type": "string", "enum": list(catalog)},
                    "caption": {
                        "type": "string",
                        "description": "文字模板上的短句，头像和现成表情省略此项。",
                        "maxLength": MEME_CAPTION_LIMIT,
                    },
                },
                "required": ["id"],
                "additionalProperties": False,
            },
        },
    }


def _read_image(path: Path) -> bytes | None:
    if path.is_symlink() or path.resolve().parent != path.parent:
        return None
    try:
        with path.open("rb") as stream:
            data = stream.read(_MAX_BYTES + 1)
    except OSError:
        return None
    if len(data) > _MAX_BYTES:
        return None
    if data.startswith(
        (b"\x89PNG\r\n\x1a\n", b"GIF87a", b"GIF89a", b"\xff\xd8\xff")
    ) or (data.startswith(b"RIFF") and data[8:12] == b"WEBP"):
        return data
    return None


async def select_sticker(
    catalog: dict[str, Sticker],
    sticker_id: object,
    *,
    event: MessageEvent,
    caption: object = None,
) -> MessageSegment | None:
    if not isinstance(sticker_id, str):
        return None
    item = catalog.get(sticker_id)
    if isinstance(item, int):
        return MessageSegment.face(item)
    if isinstance(item, MemeSticker):
        return await render_meme_sticker(item, caption, event=event)
    if item is not None and (data := await asyncio.to_thread(_read_image, item)):
        return MessageSegment.image(data)
    return None
