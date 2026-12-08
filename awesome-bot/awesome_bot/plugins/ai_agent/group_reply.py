"""OneBot group reply addressing and short batches for optional replies."""

import asyncio
import re
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass, field
from weakref import WeakValueDictionary

from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, Message, MessageSegment
from nonebot.adapters.onebot.v11.exception import OneBotV11AdapterException
from nonebot.message import event_preprocessor
from nonebot.typing import T_State
from openai.types.chat import ChatCompletionToolUnionParam

_GROUP_ACTIVITY_STATE_KEY = "ai_agent.group_activity"
_TOPIC_QUIET_SECONDS = 0.8
_TOPIC_MAX_WAIT_SECONDS = 2.0
_TOPIC_MAX_MESSAGES = 8
_TOPIC_REPLY = re.compile(r"<JOIN:([1-9][0-9]?)>[ \t]+([^\r\n]+)")

_CALLED_NAME = re.compile(
    r"^(?:小黎(?:同学|老师)?[呀啊哇]?[\s，,、：:。！!？?~\uFF5E]*)+"
)
_BARE_CALL = re.compile(
    r"(?:(?:在(?:不在|吗|嘛|么)|来了没|(?:快)?来(?:一下|下)?|过来(?:一下|下)?|"
    r"回我(?:一下|下)?)[呀啊嘛呗哈]?)?[。！？!?~\uFF5E\s]*"
)

GROUP_TOPIC_PROMPT = """\
你在看一段正在进行的群聊。优先判断最新一组消息在聊什么，再决定是否以小黎的身份接话。
默认旁听。只有当前话题直接涉及你、你的经历和朋友，或者明确碰到你自己的兴趣且你确实有一句具体的话想说，才接话。
从你的经历、偏好和正在参与的话题判断相关性。
舞蹈、书法、画画和常见后端技术可以是公开聊的兴趣。
聊这些话题时可以讲自己的感受或做法。群里追问个人资料时保持安静。
泛泛能回答、单纯附和、只有关键词重合，或成员明显只在和别人说话时，保持安静。
话题已经转走，或你刚说过类似内容时，也保持安静。
只用眼前的资料判断。要查资料、无法确认相关、或拿不准是否适合插话时，只输出 <NO_REPLY>。
要接一条被新消息盖过的问题时，选原问题的编号。
决定回复时，从这组消息里选一条最适合接的，输出一行 <JOIN:编号> 简短回复。
例如 <JOIN:2> 我以前也跳过这个，转身那拍最难卡。
"""


@dataclass
class GroupTopic:
    events: deque[GroupMessageEvent] = field(
        default_factory=lambda: deque(maxlen=_TOPIC_MAX_MESSAGES)
    )
    opened_at: float = field(default_factory=lambda: asyncio.get_running_loop().time())
    last_arrival: float = 0.0
    task: asyncio.Task[None] | None = None
    collecting: bool = True
    sending: bool = False
    interrupted: bool = False

    def add(self, event: GroupMessageEvent) -> None:
        if self.sending:
            return
        self.events.append(event)
        if self.collecting:
            self.last_arrival = asyncio.get_running_loop().time()

    def recent_messages(self) -> list[GroupMessageEvent]:
        return sorted(self.events, key=lambda event: event.time)

    async def collect(self) -> list[GroupMessageEvent]:
        loop = asyncio.get_running_loop()
        cutoff = self.opened_at + _TOPIC_MAX_WAIT_SECONDS
        while True:
            delay = min(cutoff, self.last_arrival + _TOPIC_QUIET_SECONDS) - loop.time()
            if delay <= 0:
                self.collecting = False
                batch = self.recent_messages()
                self.events.clear()
                return batch
            await asyncio.sleep(delay)

    def interrupt(self) -> None:
        if self.task is not None and not self.task.done() and not self.sending:
            self.interrupted = True
            self.task.cancel()


def parse_topic_reply(
    text: str | None,
    candidates: Sequence[GroupMessageEvent],
) -> tuple[GroupMessageEvent, str] | None:
    match = _TOPIC_REPLY.fullmatch((text or "").strip())
    if match is None:
        return None
    index = int(match[1]) - 1
    reply = match[2].strip()
    if index < len(candidates) and reply and reply != "<NO_REPLY>":
        return candidates[index], reply
    return None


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


def mentions_bot(event: GroupMessageEvent) -> bool:
    # 适配器可能从处理后的消息移除 @，原始消息仍保留对应消息段。
    return any(
        segment.type == "at" and str(segment.data.get("qq")) == str(event.self_id)
        for segment in event.original_message
    )


def group_call_only(event: GroupMessageEvent) -> bool:
    if event.reply:
        return False
    text = event.get_plaintext().strip()
    remaining = _CALLED_NAME.sub("", text)
    if not _BARE_CALL.fullmatch(remaining):
        return False
    if any(
        segment.type != "text"
        and (segment.type != "at" or str(segment.data.get("qq")) != str(event.self_id))
        for segment in event.original_message
    ):
        return False
    return remaining != text or mentions_bot(event)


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


def reply_segments(content: MessageSegment, mentions: list[int]) -> Message:
    segments = Message()
    for qq in dict.fromkeys(mentions):
        segments += MessageSegment.at(qq) + MessageSegment.text(" ")
    segments += content
    return segments
