"""OneBot 表情标签和供模型选择的本地表情库。"""

import asyncio
import re
from collections.abc import Sequence
from pathlib import Path

from nonebot.adapters.onebot.v11 import MessageSegment
from openai.types.chat import ChatCompletionToolUnionParam

STICKER_TOOL_NAME = "select_sticker"
# QQ 表情 ID 按当前 Windows NapCat 的表情表核对。
_FACES = {
    9: "大哭", 13: "呲牙", 14: "微笑", 20: "偷笑", 99: "鼓掌",
    106: "委屈", 182: "笑哭", 201: "点赞", 222: "抱抱", 264: "捂脸", 319: "比心",
}
_BUILTIN = (99, 182, 201, 222, 264, 319)
_DIRECTORY = Path(__file__).resolve().parents[3] / "data" / "stickers"
_EXTENSIONS = {".png", ".gif", ".jpg", ".jpeg", ".webp"}
_SAFE_NAME = re.compile(r"[\w-]{1,32}")
_MAX_LOCAL_STICKERS = 24
_MAX_BYTES = 3 * 1024 * 1024
_GENERIC_LABELS = {"图片", "表情", "表情包", "动画表情", "动态表情", "动态图片", "GIF"}


def is_sticker(kind: str, data: dict) -> bool:
    return kind == "mface" or (
        kind == "image" and (
            bool(data.get("emoji_id")) or str(data.get("sub_type")) == "1"
            or str(data.get("file", "")).lower().endswith(".gif")
        )
    )


def is_sticker_reaction(segments: Sequence[MessageSegment]) -> bool:
    content = [
        segment for segment in segments
        if segment.type != "text" or segment.data.get("text", "").strip()
    ]
    return bool(content) and all(
        segment.type == "face" or is_sticker(segment.type, segment.data)
        for segment in content
    )


def _summary(data: dict) -> str:
    summary = " ".join(str(data.get("summary") or "").split()).strip("[]【】")[:40]
    return "" if summary in _GENERIC_LABELS else summary


def needs_vision(kind: str, data: dict) -> bool:
    return kind in {"image", "mface"} and not (is_sticker(kind, data) and _summary(data))


def media_hint(kind: str, data: dict) -> str:
    """从 OneBot 元数据取标签，普通图片没有视觉描述。"""
    if kind == "face":
        raw = str(data.get("id", ""))
        label = _FACES.get(int(raw)) if re.fullmatch(r"[0-9]{1,6}", raw) else None
        return f"[QQ表情：{label}]" if label else "[QQ表情]"
    if kind not in {"mface", "image"}:
        return ""
    summary = _summary(data)
    if is_sticker(kind, data):
        return f"[表情包：{summary}]" if summary else "[表情包]"
    return "[图片，内容未知]"


def media_hints(segments: Sequence[MessageSegment]) -> str:
    return "".join(media_hint(segment.type, segment.data) for segment in segments)


def sticker_catalog(directory: Path = _DIRECTORY) -> dict[str, int | Path]:
    catalog: dict[str, int | Path] = {f"qq_{face}": face for face in _BUILTIN}
    try:
        root = directory.resolve()
        images = sorted(root.iterdir())
    except OSError:
        return catalog
    for path in images:
        if len(catalog) >= len(_BUILTIN) + _MAX_LOCAL_STICKERS:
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


def sticker_tool(catalog: dict[str, int | Path]) -> ChatCompletionToolUnionParam:
    labels = "、".join(
        f"{key}（{_FACES[value]}）" if isinstance(value, int) else key
        for key, value in catalog.items()
    )
    return {
        "type": "function",
        "function": {
            "name": STICKER_TOOL_NAME,
            "description": (
                "为本次回复选择一个合适的 QQ 表情或本地表情包。"
                "默认用普通回复。由你根据当前语境自行选择，避免连续发表情。"
                "可以同时给出一句短回复，也可以只发表情。"
                f"候选：{labels}。"
            ),
            "parameters": {
                "type": "object",
                "properties": {"id": {"type": "string", "enum": list(catalog)}},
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
    if data.startswith((b"\x89PNG\r\n\x1a\n", b"GIF87a", b"GIF89a", b"\xff\xd8\xff")) or (
        data.startswith(b"RIFF") and data[8:12] == b"WEBP"
    ):
        return data
    return None


async def select_sticker(catalog: dict[str, int | Path], sticker_id: object) -> MessageSegment | None:
    if not isinstance(sticker_id, str):
        return None
    item = catalog.get(sticker_id)
    if isinstance(item, int):
        return MessageSegment.face(item)
    if item is not None and (data := await asyncio.to_thread(_read_image, item)):
        return MessageSegment.image(data)
    return None
