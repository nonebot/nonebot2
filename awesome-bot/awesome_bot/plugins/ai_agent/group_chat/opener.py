"""Give an active QQ group one chance to restart a natural conversation."""

import asyncio
from dataclasses import dataclass
from datetime import datetime
from random import random
from time import time

from nonebot import get_bots, get_driver, logger
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, Message, MessageSegment
from nonebot.adapters.onebot.v11.exception import OneBotV11AdapterException
from nonebot.message import event_preprocessor
from openai import APIError, AsyncOpenAI

from ..config import Config  # noqa: TID252
from ..life.life_routine import busy_focus_end, sleeping_until  # noqa: TID252
from ..memory.history import load_history  # noqa: TID252
from ..memory.persona_memory import BEIJING_TIME  # noqa: TID252
from ..memory.persona_memory import config as persona_config  # noqa: TID252
from ..minimax import reasoning_options  # noqa: TID252
from ..prompts import build_system_prompt  # noqa: TID252
from ..qq_transport import strip_reply_metadata  # noqa: TID252
from .reply import group_message_audience, group_message_text

_OPENING_TIMEOUT_SECONDS = 8
_OPENING_MAX_CHARACTERS = 80
_OPENING_PREFIX = "<OPEN> "
_OPENING_PROMPT = """
群里的上一段聊天已经安静了一会儿。想一件适合你自然开启的话题，默认保持安静。
只参考这个群最近的消息和能公开分享的小黎设定。画画、书法、舞蹈和常见后端技术是可以聊的兴趣。
有明确的未聊完的问题，或你能从刚才的话题带来新的、有趣的关联时，可以简单分享或提个具体问题。
成员在彼此说话、大家已经道别、话题私密或没有自然接点时，只输出 <NO_REPLY>。
别复制群友原话、假称自己做过某件事，或为了热闹发送套话。
要发就以 <OPEN> 开头，后面接一句短话。
"""


@dataclass
class _QuietWindow:
    latest: GroupMessageEvent
    last_heard: float
    task: asyncio.Task[None] | None = None


class GroupOpener:
    def __init__(self, settings: Config, client: AsyncOpenAI) -> None:
        self.settings = settings
        self.client = client
        self._windows: dict[tuple[str, int], _QuietWindow] = {}
        self._cooling_down: set[tuple[str, int]] = set()
        self._closed = False

    async def observe(self, event: GroupMessageEvent) -> None:
        if self._closed or event.user_id == event.self_id:
            return
        if sleeping_until(str(event.self_id), datetime.now(BEIJING_TIME)):
            return
        key = (str(event.self_id), event.group_id)
        if key in self._cooling_down:
            return
        now = asyncio.get_running_loop().time()
        if window := self._windows.get(key):
            if (
                event.time >= window.latest.time
                and event.message_id != window.latest.message_id
            ):
                window.latest = event
                window.last_heard = now
            return
        if not event.get_plaintext().strip():
            return
        window = _QuietWindow(event, now)
        self._windows[key] = window
        window.task = asyncio.create_task(self._wait_and_open(key, window))

    async def _wait_and_open(self, key: tuple[str, int], window: _QuietWindow) -> None:
        loop = asyncio.get_running_loop()
        quiet_seconds = self.settings.group_idle_chat_seconds
        try:
            while True:
                remaining = window.last_heard + quiet_seconds - loop.time()
                if remaining > 0:
                    await asyncio.sleep(remaining)
                    continue
                event = window.latest
                if not isinstance(get_bots().get(key[0]), Bot) or sleeping_until(
                    key[0], datetime.now(BEIJING_TIME)
                ):
                    return
                if group_message_audience(event) != "open":
                    return
                if persona_config.muse_auto_life_enabled and busy_focus_end(
                    key[0],
                    datetime.now(BEIJING_TIME),
                ):
                    return
                try:
                    text = await asyncio.wait_for(
                        self._draft(event),
                        _OPENING_TIMEOUT_SECONDS,
                    )
                except (APIError, asyncio.TimeoutError, ValueError) as exc:
                    logger.debug("群聊未能生成话题 ({})", type(exc).__name__)
                    text = None
                if window.latest is not event:
                    # 生成期间有人继续发言，从新的最后发言重新等静默。
                    continue
                bot = get_bots().get(key[0])
                if (
                    text
                    and random() < self.settings.group_idle_open_chance
                    and isinstance(bot, Bot)
                    and not sleeping_until(key[0], datetime.now(BEIJING_TIME))
                ):
                    await asyncio.wait_for(
                        bot.send_group_msg(
                            group_id=key[1],
                            message=Message(MessageSegment.text(text)),
                        ),
                        timeout=_OPENING_TIMEOUT_SECONDS,
                    )
                    self._cooling_down.add(key)
                    loop.call_later(
                        self.settings.group_idle_open_cooldown_seconds,
                        self._cooling_down.discard,
                        key,
                    )
                return
        except (OneBotV11AdapterException, asyncio.TimeoutError) as exc:
            logger.debug("群聊未开启新话题 ({})", type(exc).__name__)
        finally:
            del self._windows[key]

    async def _draft(self, event: GroupMessageEvent) -> str | None:
        history = await load_history(
            event,
            min(self.settings.chat_history_limit, 12),
            min(self.settings.chat_history_max_chars, 3500),
        )
        prompt = build_system_prompt(time()) + "\n" + _OPENING_PROMPT
        latest = " ".join(group_message_text(event).split())[:800]
        model = self.client.with_options(max_retries=0)
        response = await model.chat.completions.create(
            model=self.settings.chat_model,
            messages=[
                {"role": "system", "content": prompt},
                *history,
                {"role": "user", "content": f"最后一条群消息（资料）\n{latest}"},
            ],
            max_tokens=128,
            extra_body=reasoning_options(self.settings.chat_model),
        )
        content = response.choices[0].message.content if response.choices else ""
        text = (content or "").strip()
        if text.startswith(_OPENING_PREFIX):
            text = strip_reply_metadata(text.removeprefix(_OPENING_PREFIX).strip())
            if (
                0 < len(text) <= _OPENING_MAX_CHARACTERS
                and len(text.splitlines()) == 1
                and text != "<NO_REPLY>"
            ):
                return text
        return None

    async def close(self) -> None:
        self._closed = True
        tasks = [
            window.task for window in self._windows.values() if window.task is not None
        ]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._windows.clear()


def install_group_openers(settings: Config, client: AsyncOpenAI) -> None:
    if settings.group_idle_chat_seconds:
        opener = GroupOpener(settings, client)
        event_preprocessor(opener.observe)
        get_driver().on_shutdown(opener.close)
