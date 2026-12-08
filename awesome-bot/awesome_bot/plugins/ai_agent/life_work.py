"""Run a suitable local regression check during Xiaoli's work review."""

import asyncio
import re
import sys
from pathlib import Path

_PROJECT = Path(__file__).resolve().parents[3]
_WORK_CHECKS = (
    "test_chat_replies.py",
    "test_chat_retrieval.py",
    "test_recent_cache.py",
    "test_persona_memory.py",
    "test_chat_clock.py",
)


async def run_work_check(weekday: int) -> str:
    test_file = _WORK_CHECKS[weekday]
    if not (_PROJECT / "tests" / test_file).is_file():
        return "当前部署没有本地测试文件，今天的回归没有执行。"
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "unittest",
        "discover",
        "-s",
        "tests",
        "-p",
        test_file,
        cwd=_PROJECT,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        _, result = await asyncio.wait_for(process.communicate(), timeout=30)
    except asyncio.TimeoutError:
        if process.returncode is None:
            process.kill()
        await process.communicate()
        return f"本地回归 {test_file} 超过30秒，运行已结束。"
    except asyncio.CancelledError:
        if process.returncode is None:
            process.kill()
        await process.communicate()
        raise
    match = re.search(rb"Ran (\d+) tests?", result)
    count = int(match[1]) if match else 0
    if not process.returncode and count:
        return f"实际运行的本地回归 {test_file} 通过了 {count} 项测试。"
    return f"实际运行的本地回归 {test_file} 没有通过，运行了 {count} 项测试。"
