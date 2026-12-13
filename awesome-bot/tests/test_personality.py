"""Xiaoli's persona is fixed across senders and conversations."""

from pathlib import Path
from runpy import run_path
from unittest import IsolatedAsyncioTestCase

MODULE = (
    Path(__file__).resolve().parents[1] / "awesome_bot/plugins/ai_agent/personality.py"
)


class PersonalityTests(IsolatedAsyncioTestCase):
    async def test_no_chat_or_administrator_style_state_is_loaded(self) -> None:
        personality = run_path(str(MODULE))
        load = personality["load_personality"]
        first = await load(1001)
        second = await load(2002)
        self.assertEqual(first.hints(), ())
        self.assertEqual(second.hints(), ())
        self.assertEqual(first, second)
        self.assertNotIn("learn_from_admin", personality)
        self.assertNotIn("reset_personality", personality)
