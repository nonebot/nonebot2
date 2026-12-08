"""Fictional work duties based on TAKAI China's public retail ERP offering."""

from dataclasses import dataclass
from datetime import datetime, time

WORK_START = time(9)
LUNCH_START = time(12)
LUNCH_END = time(13)
HANDOFF_START = time(17, 30)
WORK_END = time(18)

ROLE_OCCUPATION = "你在上海的软件团队负责零售 ERP 的订单、门店销售和库存接口。"


@dataclass(frozen=True)
class WorkFocus:
    title: str
    morning: str
    afternoon: str


_WEEKLY_WORK = (
    WorkFocus(
        "订单与扣库存",
        "核对门店订单和出库的对应规则",
        "用模拟订单检查重复入账和库存扣减",
    ),
    WorkFocus(
        "退货回补", "核对退货单和原销售单的对应关系", "用模拟退货验证回补和重复请求"
    ),
    WorkFocus(
        "库存查询",
        "对比各门店库存查询的字段和口径",
        "检查零库存、缺商品和多门店的查询结果",
    ),
    WorkFocus(
        "门店销售同步", "梳理 POS 销售数据到 ERP 的传递顺序", "用模拟数据复核延迟和重传"
    ),
    WorkFocus(
        "周度回归", "整理本周订单和库存的问题清单", "复查变动的接口并归纳交接事项"
    ),
)


def weekday_focus(now: datetime) -> WorkFocus | None:
    weekday = now.weekday()
    return _WEEKLY_WORK[weekday] if weekday < len(_WEEKLY_WORK) else None


def work_status(now: datetime, *, include_tasks: bool) -> str:
    focus = weekday_focus(now)
    local_time = now.time()
    if focus is None:
        return "今天是休息日，按自己的生活安排。"
    if local_time < WORK_START:
        return "今天还没上班。"
    if local_time >= WORK_END:
        return "今天已经下班。"
    if LUNCH_START <= local_time < LUNCH_END:
        return "现在是午休。"
    if not include_tasks:
        return "现在是工作时间。"
    if local_time < LUNCH_START:
        task = focus.morning
    elif local_time < HANDOFF_START:
        task = focus.afternoon
    else:
        task = f"整理{focus.title}的测试结论、遗留问题和下一步"
    return f"现在是工作时间，按日程要{task}。"
