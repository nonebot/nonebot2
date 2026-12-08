"""Pin down the local chat clock around morning and midnight."""

import sys
from datetime import datetime, timezone
from importlib import import_module
from pathlib import Path
from types import ModuleType
from unittest import TestCase
from unittest.mock import patch


def load_prompts() -> ModuleType:
    package = ModuleType("_xiaoli_prompts_test")
    package.__path__ = [
        str(Path(__file__).resolve().parents[1] / "awesome_bot/plugins/ai_agent")
    ]
    with patch.dict(sys.modules, {package.__name__: package}):
        return import_module(f"{package.__name__}.prompts")


PROMPTS = load_prompts()


class ChatClockTests(TestCase):
    def test_utc_night_is_beijing_morning(self) -> None:
        epoch = datetime(2026, 12, 8, 2, 30, tzinfo=timezone.utc).timestamp()
        self.assertEqual(
            PROMPTS.format_message_time(epoch), "北京时间 2026-12-08 10:30:00"
        )
        self.assertIn(
            "当前北京时间是 2026-12-08（星期二） 上午 10:30",
            PROMPTS.build_system_prompt(epoch),
        )

    def test_relative_dates_follow_beijing_midnight(self) -> None:
        epoch = datetime(2026, 12, 31, 16, 1, tzinfo=timezone.utc).timestamp()
        prompt = PROMPTS.build_system_prompt(epoch)
        self.assertIn("当前北京时间是 2027-01-01（星期五） 凌晨 00:01", prompt)
        self.assertIn("昨天是 2026-12-31（星期四）", prompt)
        self.assertIn("明天是 2027-01-02（星期六）", prompt)
