"""OneBot group reply addressing and explicit group mentions."""

from dataclasses import dataclass
from weakref import WeakValueDictionary

from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, Message, MessageSegment
from nonebot.adapters.onebot.v11.exception import OneBotV11AdapterException
from nonebot.message import event_preprocessor
from nonebot.typing import T_State
from openai.types.chat import ChatCompletionToolUnionParam

_GROUP_ACTIVITY_STATE_KEY = "ai_agent.group_activity"


@dataclass
class _GroupActivity:
    time: int
    message_id: int


# 事件状态持有引用，回复等待期间，同群的新事件仍更新这份记录。
_group_activity: WeakValueDictionary[tuple[int, int], _GroupActivity] = (
    WeakValueDictionary()
)


@event_preprocessor
async def track_group_activity(event: GroupMessageEvent, state: T_State) -> None:
    key = (event.self_id, event.group_id)
    activity = _group_activity.setdefault(
        key,
        _GroupActivity(event.time, event.message_id),
    )
    if event.time >= activity.time:
        activity.time = event.time
        activity.message_id = event.message_id
    state[_GROUP_ACTIVITY_STATE_KEY] = activity


def should_quote_group_reply(event: GroupMessageEvent, state: T_State) -> bool:
    activity = state.get(_GROUP_ACTIVITY_STATE_KEY)
    return activity is not None and activity.message_id != event.message_id


MENTION_TOOL_NAME = "mention_group_member"
MENTION_TOOL: ChatCompletionToolUnionParam = {
    "type": "function",
    "function": {
        "name": MENTION_TOOL_NAME,
        "description": (
            "在当前群回复中 @ 一名群成员。在对话确实需要提醒该成员时调用。"
            "优先使用消息中对应的 QQ 号，也可以用完整群名片或昵称。"
            "同名有歧义时请对方补充 QQ 号。"
        ),
        "parameters": {
            "type": "object",
            "properties": {"target": {"type": "string", "minLength": 1}},
            "required": ["target"],
            "additionalProperties": False,
        },
    },
}


def group_message_text(event: GroupMessageEvent) -> str:
    """Preserve where the sender mentioned other group members in the text."""
    parts = []
    for segment in event.original_message:
        if segment.type == "text":
            parts.append(segment.data["text"])
        elif segment.type == "at":
            qq = str(segment.data.get("qq", ""))
            if qq.isascii() and qq.isdecimal() and qq != str(event.self_id):
                parts.append(f"[@群成员 QQ:{qq}]")
    return "".join(parts).strip()


async def resolve_mention(
    bot: Bot,
    event: GroupMessageEvent,
    target: object,
) -> dict[str, str | int]:
    if not isinstance(target, str) or not target.strip():
        return {"status": "invalid", "detail": "请提供 QQ 号、群名片或昵称。"}
    target = target.strip().casefold()

    try:
        members = await bot.get_group_member_list(group_id=event.group_id)
    except OneBotV11AdapterException:
        return {"status": "unavailable", "detail": "当前群的成员列表暂时无法查询。"}
    if not isinstance(members, list):
        return {"status": "unavailable", "detail": "当前群的成员列表暂时无法查询。"}

    by_id = target.isascii() and target.isdecimal()
    matches = set()
    for member in members:
        if not isinstance(member, dict):
            continue
        qq = str(member.get("user_id", ""))
        if not qq.isascii() or not qq.isdecimal() or int(qq) in {0, event.self_id}:
            continue
        names = {
            str(member.get("card") or "").strip().casefold(),
            str(member.get("nickname") or "").strip().casefold(),
        }
        if target == qq or (not by_id and target in names):
            matches.add(int(qq))

    if len(matches) == 1:
        return {"status": "selected", "qq": matches.pop()}
    if matches:
        return {"status": "ambiguous", "detail": "当前群有多个同名成员，请补充 QQ 号。"}
    return {"status": "not_found", "detail": "当前群没有找到对应成员。"}


def reply_segments(text: str, mentions: list[int]) -> Message:
    segments = Message()
    for qq in dict.fromkeys(mentions):
        segments += MessageSegment.at(qq) + MessageSegment.text(" ")
    segments += MessageSegment.text(text)
    return segments
