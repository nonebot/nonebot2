"""Direct QQ commands for the administrator to inspect or reset style learning."""

import asyncio
import sqlite3

from nonebot import get_plugin_config, logger, on_command
from nonebot.adapters.onebot.v11 import Message, MessageEvent, MessageSegment
from nonebot.params import CommandArg

from .config import Config
from .life_project import latest_project_report
from .persona_memory import config as persona_config
from .persona_memory import is_admin_private
from .personality import load_personality, reset_personality

_USAGE = "可用命令：/小黎管理 状态、/小黎管理 风格、/小黎管理 重置风格"
config = get_plugin_config(Config)
admin = on_command("小黎管理", rule=is_admin_private, priority=7, block=True)
project = on_command("项目进展", rule=is_admin_private, priority=7, block=True)


async def run_admin_command(event: MessageEvent, command: str) -> str:
    if not is_admin_private(event):
        return "这个命令仅供管理员在好友私聊使用。"
    if command == "状态":
        group = "允许主动接话" if config.group_proactive_reply_enabled else "只回应点名"
        schedule = (
            "定时生活记录已开启"
            if persona_config.muse_auto_life_enabled
            else "定时生活记录已关闭"
        )
        return f"群聊{group}。{schedule}。风格从管理员的好友私聊里学习。"
    if command == "风格":
        profile = await load_personality(event.self_id)
        return "\n".join(profile.hints()) or "小黎目前使用初始风格。"
    if command == "重置风格":
        try:
            await reset_personality(event.self_id, event.time)
        except (OSError, sqlite3.Error) as exc:
            logger.warning("重置小黎的风格失败 ({})", type(exc).__name__)
            return "这次重置没成功，可以稍后再试。"
        return "小黎已恢复初始风格。"
    return _USAGE


@admin.handle()
async def handle_admin(event: MessageEvent, args: Message = CommandArg()) -> None:
    result = await run_admin_command(event, args.extract_plain_text().strip())
    await admin.finish(MessageSegment.text(result))


@project.handle()
async def handle_project(event: MessageEvent) -> None:
    report = await asyncio.to_thread(latest_project_report, str(event.self_id))
    if report is None:
        await project.finish("我的资料助手还没跑过演示，下一次项目时间会产出结果。")
    result = await asyncio.to_thread(report.read_text, encoding="utf-8")
    await project.finish(result)
