"""Exercise administrator access and persistent, bounded personality changes."""

import asyncio
import importlib
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from types import ModuleType, SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from nonebot.adapters.onebot.v11 import Message, PrivateMessageEvent

PACKAGE = "_xiaoli_personality_test"
package = ModuleType(PACKAGE)
package.__path__ = [
    str(Path(__file__).resolve().parents[1] / "awesome_bot/plugins/ai_agent")
]
sys.modules[PACKAGE] = package
with patch("nonebot.get_plugin_config", side_effect=lambda model: model()):
    personality = importlib.import_module(f"{PACKAGE}.personality")
    persona_memory = importlib.import_module(f"{PACKAGE}.persona_memory")


def private(
    message_id: int, *, user: int = 1001, subtype: str = "friend"
) -> PrivateMessageEvent:
    return PrivateMessageEvent.model_construct(
        self_id=2001,
        user_id=user,
        sub_type=subtype,
        message_id=message_id,
        time=1796630400,
        message=Message("说重点，先听我说哈哈哈"),
    )


class PersonalityTests(IsolatedAsyncioTestCase):
    async def test_learning_requires_admin_friend_and_uses_distinct_messages(
        self,
    ) -> None:
        driver = SimpleNamespace(config=SimpleNamespace(superusers={"1001"}))
        with (
            TemporaryDirectory() as directory,
            patch.object(personality, "_DATABASE", Path(directory) / "style.sqlite3"),
            patch.object(persona_memory, "get_driver", return_value=driver),
        ):
            await personality.learn_from_admin(
                [private(1, user=1002), private(2, subtype="group")]
            )
            self.assertEqual(
                await personality.load_personality(2001), personality.Personality()
            )
            self.assertFalse(personality._DATABASE.exists())
            repeated = [private(3), private(3)]
            await asyncio.gather(
                personality.learn_from_admin(repeated),
                personality.learn_from_admin(repeated),
            )
            style = await personality.load_personality(2001)
            self.assertEqual(style.values(), (1, 1, -1))
            self.assertEqual(style.hints(), ())
            await personality.learn_from_admin([private(4), private(5)])
            style = await personality.load_personality(2001)
            self.assertEqual(style.values(), (3, 3, -3))
            self.assertEqual(len(style.hints()), 3)
            self.assertEqual((await personality.load_personality(2002)).hints(), ())
            with closing(sqlite3.connect(personality._DATABASE)) as db:
                records = list(db.iterdump())
            self.assertFalse(any("哈哈哈" in line for line in records))
            await personality.reset_personality(2001, 1796630400)
            await personality.learn_from_admin([private(6), private(7), private(8)])
            self.assertEqual((await personality.load_personality(2001)).hints(), ())

    async def test_scores_get_no_larger_after_the_bound(self) -> None:
        style = personality.Personality()
        for _ in range(100):
            style = style.adjust(personality.Personality(1, -1, 0))
        self.assertEqual(style.values(), (12, -12, 0))
