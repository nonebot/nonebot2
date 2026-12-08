"""Concrete role activities whose phase follows the Beijing clock."""

import hashlib
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from functools import lru_cache
from pathlib import Path
from random import Random

from pydantic import BaseModel, ConfigDict, Field

from .work_schedule import personal_project_time

_FOCUS_DURATION = timedelta(hours=2)
_FOCUS_DAYS_PER_WEEK = 3
_DAYS_PER_WEEK = 7
_FOCUS_STARTS = range(9 * 60, 19 * 60 + 1)
_MENUS = ("番茄牛腩饭", "鸡丝凉面", "菌菇鸡肉饭", "馄饨", "青菜鸡蛋面", "照烧鸡腿饭")
_PLANS = Path(__file__).resolve().parents[3] / "data" / "xiaoli-life-plans.sqlite3"


class PersonalPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    activity: str = Field(min_length=1, max_length=38)
    starts_at: datetime
    duration_minutes: int = Field(ge=15, le=120)


@dataclass(frozen=True)
class Activity:
    name: str
    start: datetime
    end: datetime


def _open_plans() -> sqlite3.Connection:
    _PLANS.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(_PLANS)
    db.execute("""CREATE TABLE IF NOT EXISTS plans (
        persona TEXT, day TEXT, name TEXT, start TEXT, end TEXT, request_id TEXT,
        PRIMARY KEY (persona, day)
    )""")
    return db


def personal_plans(persona_id: str, now: datetime) -> tuple[Activity, ...]:
    with closing(_open_plans()) as db:
        return tuple(
            Activity(name, datetime.fromisoformat(start), datetime.fromisoformat(end))
            for name, start, end in db.execute(
                "SELECT name, start, end FROM plans "
                "WHERE persona=? AND day BETWEEN ? AND ?",
                (
                    persona_id,
                    now.date().isoformat(),
                    (now.date() + timedelta(days=1)).isoformat(),
                ),
            )
        )


def find_personal_plan(persona_id: str, request_id: str) -> Activity | None:
    with closing(_open_plans()) as db:
        row = db.execute(
            "SELECT name, start, end FROM plans WHERE persona=? AND request_id=?",
            (persona_id, request_id),
        ).fetchone()
    return (
        Activity(row[0], datetime.fromisoformat(row[1]), datetime.fromisoformat(row[2]))
        if row
        else None
    )


def reserve_personal_plan(
    persona_id: str,
    now: datetime,
    proposal: PersonalPlan,
    request_id: str,
    reserved_times: tuple[datetime, ...],
) -> Activity | None:
    """检查角色日程和已确认的约聊，以请求 ID 保存可重试的本地安排。"""
    start = proposal.starts_at
    if start.tzinfo is None:
        start = start.replace(tzinfo=now.tzinfo)
    start = start.astimezone(now.tzinfo).replace(second=0, microsecond=0)
    end = start + timedelta(minutes=proposal.duration_minutes)
    if not (
        now < start
        and now.date() <= start.date() <= now.date() + timedelta(days=1)
        and start.date() == end.date()
        and time(7) <= start.time() < end.time() <= time(23)
    ):
        return None
    if any(
        busy_reason(persona_id, start + timedelta(minutes=i))
        for i in range(proposal.duration_minutes)
    ):
        return None
    if any(start <= when < end for when in reserved_times):
        return None
    # 可能已有同一请求的落库记录，读取实际保存的时间和活动名称。
    with closing(_open_plans()) as db, db:
        db.execute(
            "INSERT OR IGNORE INTO plans VALUES (?, ?, ?, ?, ?, ?)",
            (
                persona_id,
                start.date().isoformat(),
                proposal.activity,
                start.isoformat(),
                end.isoformat(),
                request_id,
            ),
        )
        row = db.execute(
            "SELECT name, start, end FROM plans WHERE persona=? AND day=? "
            "AND request_id=?",
            (persona_id, start.date().isoformat(), request_id),
        ).fetchone()
    return (
        Activity(row[0], datetime.fromisoformat(row[1]), datetime.fromisoformat(row[2]))
        if row
        else None
    )


@dataclass(frozen=True)
class Meal:
    name: str
    dish: str
    ordered: datetime
    expected: datetime
    arrived: datetime
    finished: datetime

    def status(self, now: datetime) -> str:
        if not self.dish:
            return f"今天{self.name}没什么胃口，决定先不吃。"
        if now < self.ordered:
            return (
                f"今天{self.name}已经决定吃{self.dish}，打算{self.ordered:%H:%M}点餐。"
            )
        if now < self.arrived:
            late = (
                "预计时间已过，外卖还在路上" if now >= self.expected else "正在等外卖"
            )
            return f"{self.name}{self.ordered:%H:%M}点的{self.dish}，{late}。"
        if now < self.finished:
            return f"{self.name}的{self.dish}{self.arrived:%H:%M}到了，正在吃。"
        return f"{self.name}吃的{self.dish}，大约{self.finished:%H:%M}吃完。"


def meals_for(persona_id: str, now: datetime) -> tuple[Meal, Meal]:
    # Each role day has one decision whose state can be reconstructed after restart.
    seed = hashlib.sha256(f"{persona_id}:{now.date().isoformat()}".encode()).digest()
    meals = []
    for index, name in enumerate(("午饭", "晚饭")):
        order = now.replace(
            hour=(11, 18)[index], minute=(0, 5)[index], second=0, microsecond=0
        )
        expected = order + timedelta(minutes=(60, 40)[index])
        arrived = expected + timedelta(minutes=(0, 10, 20, 30)[seed[index] % 4])
        finished = arrived + timedelta(minutes=15 + 5 * (seed[index + 2] % 3))
        dish = _MENUS[seed[index + 4] % len(_MENUS)] if seed[index + 6] % 15 else ""
        meals.append(Meal(name, dish, order, expected, arrived, finished))
    return meals[0], meals[1]


@lru_cache(maxsize=128)
def _weekly_focus_starts(persona_id: str, monday: date) -> dict[int, timedelta]:
    rng = Random(f"{persona_id}:{monday.isoformat()}")
    days = rng.sample(range(_DAYS_PER_WEEK), _FOCUS_DAYS_PER_WEEK)
    return {day: timedelta(minutes=rng.choice(_FOCUS_STARTS)) for day in days}


def busy_focus_end(persona_id: str, now: datetime) -> datetime | None:
    weekday = now.weekday()
    monday = now.date() - timedelta(days=weekday)
    offset = _weekly_focus_starts(persona_id, monday).get(weekday)
    if offset is None:
        return None
    start = datetime.combine(now.date(), time.min, tzinfo=now.tzinfo) + offset
    end = start + _FOCUS_DURATION
    return end if start <= now < end else None


def busy_reason(
    persona_id: str, now: datetime, plans: tuple[Activity, ...] = ()
) -> str:
    if busy_focus_end(persona_id, now):
        return "在忙手头的事"
    if any(
        meal.dish and meal.arrived <= now < meal.finished
        for meal in meals_for(persona_id, now)
    ):
        return "在吃饭"
    if personal_project_time(now):
        return "在弄自己的项目"
    for plan in plans:
        if plan.start <= now < plan.end:
            return f"在{plan.name}"
    return ""


def next_free_time(
    persona_id: str, now: datetime, plans: tuple[Activity, ...] = ()
) -> datetime:
    candidate = now.replace(second=0, microsecond=0) + timedelta(minutes=1)
    while busy_reason(persona_id, candidate, plans):
        candidate += timedelta(minutes=1)
    return candidate


def meal_context(persona_id: str, now: datetime) -> str:
    return "".join(meal.status(now) for meal in meals_for(persona_id, now))
