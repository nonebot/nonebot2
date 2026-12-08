"""Xiaoli's work hours and recurring Agent development tasks."""

from dataclasses import dataclass
from datetime import datetime, time
from typing import Literal

WORK_START = time(9)
LUNCH_START = time(12)
LUNCH_END = time(13)
HANDOFF_START = time(17, 30)
WORK_END = time(18)

ROLE_OCCUPATION = (
    "你在上海的软件团队做 Agent 开发。公司业务、客户和内部资料需要保密。"
    "你也有自己的小项目，用公开文档做一个能给出出处的本地资料助手。"
)


@dataclass(frozen=True)
class WorkFocus:
    title: str
    morning: str
    afternoon: str


_WEEKLY_WORK = (
    WorkFocus(
        "工具调用",
        "核对知识库检索、引用和工具参数",
        "用测试用例检查漏调、参数缺失和超时回退",
    ),
    WorkFocus(
        "检索与记忆", "检查多轮追问丢失上下文的样例", "对比召回和引用是否指向正确资料"
    ),
    WorkFocus(
        "工作流与状态",
        "梳理 Agent 任务中断、取消和恢复的状态变化",
        "用模拟任务验证重试和恢复时的行为",
    ),
    WorkFocus(
        "评测和排障",
        "从失败链路挑选可复现的评测样例",
        "对比工具调用成功率、引用正确率和耗时",
    ),
    WorkFocus("周度回归", "重跑本周改动覆盖的测试集", "整理回归结果、已知问题和下一步"),
)


def weekday_focus(now: datetime) -> WorkFocus | None:
    weekday = now.weekday()
    return _WEEKLY_WORK[weekday] if weekday < len(_WEEKLY_WORK) else None


def work_load(now: datetime) -> Literal["项目工作", "杂事", "空闲"]:
    # 工作量随日期轮换，同一天重启仍能得到一致的日程。
    rotation = ("项目工作", "项目工作", "杂事", "空闲", "项目工作")
    slot = (now.weekday() + 2 * now.isocalendar().week) % len(rotation)
    return rotation[slot]


def personal_project_time(now: datetime) -> bool:
    local_time = now.time()
    start = {2: time(20), 5: time(15)}.get(now.weekday())
    regular = start is not None and start <= local_time < start.replace(
        hour=start.hour + 1
    )
    free_workday = weekday_focus(now) is not None and work_load(now) == "空闲"
    return regular or (free_workday and time(14) <= local_time < time(15))


def work_status(now: datetime, *, include_tasks: bool) -> str:
    focus = weekday_focus(now)
    local_time = now.time()
    if include_tasks and personal_project_time(now):
        return "现在是自己的项目时间，可以推进本地资料助手的一个小任务。"
    if focus is None:
        return "今天是休息日，按自己的生活安排。"
    if not WORK_START <= local_time < WORK_END:
        return "今天还没上班。" if local_time < WORK_START else "今天已经下班。"
    if LUNCH_START <= local_time < LUNCH_END:
        return "现在是午休。"
    load = work_load(now)
    if load != "项目工作" or not include_tasks:
        return {
            "项目工作": "现在是工作时间。",
            "空闲": "今天手头没有公司任务，现在有空。",
            "杂事": "今天主要处理零散的工作，空下来可以继续做自己的事。",
        }[load]
    if local_time < LUNCH_START:
        task = focus.morning
    elif local_time < HANDOFF_START:
        task = focus.afternoon
    else:
        task = f"整理{focus.title}的测试结论、遗留问题和下一步"
    return f"现在是工作时间，按日程要{task}。"
