"""Persist bounded style preferences learned from an administrator's chat."""

from __future__ import annotations

import asyncio
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from nonebot import logger

from .persona_memory import is_admin_private

if TYPE_CHECKING:
    from collections.abc import Sequence

    from nonebot.adapters.onebot.v11 import PrivateMessageEvent

_DATABASE = Path(__file__).resolve().parents[3] / "data/ai_agent/personality.sqlite3"
_MAX_SCORE = 12
_MIN_SIGNAL = 3
_MAX_OBSERVATIONS = 256


@dataclass(frozen=True)
class Personality:
    brevity: int = 0
    humor: int = 0
    practicality: int = 0

    def hints(self) -> tuple[str, ...]:
        scales = (
            (self.brevity, "需要解释时说得稍具体些。", "闲聊时更愿意直说重点。"),
            (self.humor, "玩笑收一点，语气依然亲切。", "合适时更爱接一点小玩笑。"),
            (
                self.practicality,
                "对方倾诉时多听一会儿。",
                "对方想解决问题时先给一个具体做法。",
            ),
        )
        return tuple(
            positive if score > 0 else negative
            for score, negative, positive in scales
            if abs(score) >= _MIN_SIGNAL
        )

    def adjust(self, observation: Personality) -> Personality:
        return Personality(
            *(
                max(-_MAX_SCORE, min(_MAX_SCORE, current + step))
                for current, step in zip(
                    self.values(),
                    observation.values(),
                    strict=True,
                )
            )
        )

    def values(self) -> tuple[int, int, int]:
        return self.brevity, self.humor, self.practicality


def _preference(text: str, positive: tuple[str, ...], negative: tuple[str, ...]) -> int:
    return int(any(cue in text for cue in positive)) - int(
        any(cue in text for cue in negative)
    )


def _observe_text(text: str) -> Personality:
    # 只提取预设的风格信号，原始聊天和任意指令都不写入性格配置。
    return Personality(
        brevity=_preference(
            text,
            ("说重点", "简短一点", "少说两句", "简洁一点"),
            ("说详细点", "多讲一点", "讲清楚一点", "详细一点"),
        ),
        humor=_preference(
            text,
            ("哈哈哈", "嘿嘿", "好好笑", "活泼一点", "幽默一点"),
            ("别开玩笑", "少开玩笑", "认真一点", "别贫"),
        ),
        practicality=_preference(
            text,
            ("给个具体办法", "先给一个办法", "直接给个建议", "给个可做的办法"),
            ("先听我说", "让我说完", "不用给建议", "先别给建议"),
        ),
    )


def _connect() -> sqlite3.Connection:
    _DATABASE.parent.mkdir(parents=True, exist_ok=True)
    return sqlite3.connect(_DATABASE, timeout=2)


def _read_profile(db: sqlite3.Connection, self_id: int) -> Personality:
    row = db.execute(
        "SELECT brevity, humor, practicality FROM personality WHERE bot_id = ?",
        (self_id,),
    ).fetchone()
    return Personality(*row) if row is not None else Personality()


def _load(self_id: int) -> Personality:
    if not _DATABASE.is_file():
        return Personality()
    with closing(_connect()) as db:
        return _read_profile(db, self_id)


def _create_tables(db: sqlite3.Connection) -> None:
    db.execute("""
        CREATE TABLE IF NOT EXISTS personality (
            bot_id INTEGER PRIMARY KEY,
            brevity INTEGER NOT NULL, humor INTEGER NOT NULL,
            practicality INTEGER NOT NULL, reset_after INTEGER NOT NULL DEFAULT -1
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS observations (
            bot_id INTEGER NOT NULL, sender_id INTEGER NOT NULL,
            message_id INTEGER NOT NULL, event_time INTEGER NOT NULL,
            UNIQUE (bot_id, sender_id, message_id, event_time)
        )
    """)


def _save_observations(
    self_id: int,
    observations: Sequence[tuple[int, int, int, Personality]],
) -> None:
    with closing(_connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        _create_tables(db)
        style = _read_profile(db, self_id)
        watermark = db.execute(
            "SELECT reset_after FROM personality WHERE bot_id = ?",
            (self_id,),
        ).fetchone()
        reset_after = watermark[0] if watermark is not None else -1
        for sender, message_id, event_time, observation in observations:
            # 重置前的消息即使晚到，也不能把已清除的风格偏好加回来。
            if event_time <= reset_after:
                continue
            inserted = db.execute(
                "INSERT OR IGNORE INTO observations VALUES (?, ?, ?, ?)",
                (self_id, sender, message_id, event_time),
            )
            if inserted.rowcount:
                style = style.adjust(observation)
        db.execute(
            "INSERT OR REPLACE INTO personality VALUES (?, ?, ?, ?, ?)",
            (self_id, *style.values(), reset_after),
        )
        db.execute(
            """
            DELETE FROM observations WHERE bot_id = ? AND rowid NOT IN (
                SELECT rowid FROM observations WHERE bot_id = ?
                ORDER BY rowid DESC LIMIT ?
            )
            """,
            (self_id, self_id, _MAX_OBSERVATIONS),
        )


async def learn_from_admin(events: Sequence[PrivateMessageEvent]) -> None:
    if not events:
        return
    self_id = events[0].self_id
    observations = []
    for event in events:
        if event.self_id != self_id or not is_admin_private(event):
            continue
        text = event.get_plaintext().strip()
        if not text or text.startswith("/"):
            continue
        if (observation := _observe_text(text)) != Personality():
            observations.append(
                (event.user_id, event.message_id, event.time, observation),
            )
    if observations:
        try:
            await asyncio.to_thread(_save_observations, self_id, observations)
        except (OSError, sqlite3.Error) as exc:
            logger.warning("小黎的风格学习未保存 ({})", type(exc).__name__)


async def load_personality(self_id: int) -> Personality:
    try:
        return await asyncio.to_thread(_load, self_id)
    except (OSError, sqlite3.Error) as exc:
        logger.warning("无法读取小黎的风格 ({})", type(exc).__name__)
        return Personality()


def _reset(self_id: int, event_time: int) -> None:
    with closing(_connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        _create_tables(db)
        db.execute(
            """
            INSERT INTO personality VALUES (?, 0, 0, 0, ?)
            ON CONFLICT (bot_id) DO UPDATE SET brevity = 0, humor = 0, practicality = 0,
                reset_after = excluded.reset_after
            WHERE excluded.reset_after > reset_after
            """,
            (self_id, event_time),
        )


async def reset_personality(self_id: int, event_time: int) -> None:
    await asyncio.to_thread(_reset, self_id, event_time)
