"""Verify name recognition and evidence requirements in group profiles."""

import importlib
import sys
from pathlib import Path
from types import ModuleType
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, Mock

from nonebot.adapters.onebot.v11 import GroupMessageEvent, Message

PACKAGE = "_group_people_test"
package = ModuleType(PACKAGE)
package.__path__ = [
    str(Path(__file__).resolve().parents[1] / "awesome_bot/plugins/ai_agent")
]
sys.modules[PACKAGE] = package
people = importlib.import_module(f"{PACKAGE}.group_people")
group_reply = importlib.import_module(f"{PACKAGE}.group_reply")


def line(
    mid: int,
    user_id: int,
    text: str,
    *,
    mentions: tuple[int, ...] = (),
    reply: int | None = None,
) -> people._Line:
    return people._Line(mid, user_id, text, mid, reply, mentions)


class GroupPeopleTests(TestCase):
    def test_self_introduction_uses_only_the_speakers_name(self) -> None:
        lines = [
            line(1, 11, "我叫林晓，大家叫我小林就行"),
            line(2, 99, "我叫你先查日志"),
            line(3, 22, "他叫阿浩"),
            line(4, 100, "我叫别针"),
        ]
        self.assertEqual(
            people.explicit_introductions(lines, 100),
            [
                people.AliasEvidence(11, "林晓", (1,)),
                people.AliasEvidence(11, "小林", (1,)),
            ],
        )

    def test_context_needs_two_callers_and_links_their_actual_turns(self) -> None:
        lines = [
            line(1, 22, "小林，你的课几点？"),
            line(2, 11, "四点上课", reply=1),
            line(3, 33, "小林，你拍完画了吗？"),
            line(4, 11, "已经拍好了"),
            line(5, 22, "小林你现在方便吗", mentions=(55,)),
        ]
        draft = people._AliasDraft(alias="小林", user_id="11", message_ids=[1, 2, 3, 4])
        self.assertEqual(
            people.validate_context_alias(draft, lines, 100),
            people.AliasEvidence(11, "小林", (1, 2, 3, 4)),
        )
        for draft in (
            people._AliasDraft(alias="小林", user_id="11", message_ids=[1, 2]),
            people._AliasDraft(alias="小林", user_id="11", message_ids=[1, 2, 5]),
            people._AliasDraft(alias="小明", user_id="11", message_ids=[1, 2, 3, 4]),
            people._AliasDraft(alias="小林", user_id="22", message_ids=[1, 2, 3, 4]),
        ):
            with self.subTest(draft=draft):
                self.assertIsNone(people.validate_context_alias(draft, lines, 100))

    def test_an_alias_is_only_an_addressee_in_a_call_and_can_be_ambiguous(self) -> None:
        names = {"小林": {11, 12}, "一一": {11}, "北海": {100}}
        self.assertEqual(people.named_addressee("小林，你有空吗", names), {11, 12})
        self.assertEqual(people.named_addressee("北海？", names), {100})
        self.assertIsNone(people.named_addressee("她说「快点，一一你有空吗」", names))
        self.assertIsNone(people.named_addressee("昨天小林帮我们看了日志", names))

        message = Message("北海，你帮我看看")
        event = GroupMessageEvent.model_construct(
            self_id=100,
            user_id=55,
            group_id=23,
            message=message,
            original_message=message,
        )
        directory = people.GroupPeople(None, "")
        directory.groups[(100, 23)] = people._GroupDirectory(
            learned_names=[("北海", 100)]
        )
        targets = people.named_addressee(event.get_plaintext(), directory.names(event))
        self.assertEqual(
            group_reply.group_message_audience(event, named_targets=targets), "direct"
        )
        self.assertEqual(
            group_reply.group_message_audience(event, named_targets={12}), "other"
        )
        self.assertNotEqual(
            group_reply.group_message_audience(event, named_targets={100, 12}),
            "direct",
        )
        another_group = event.model_copy(update={"group_id": 995})
        self.assertNotIn("北海", directory.names(another_group))


class GroupMentionTests(IsolatedAsyncioTestCase):
    async def test_learned_name_is_resolved_only_among_current_group_members(
        self,
    ) -> None:
        event = GroupMessageEvent.model_construct(self_id=100, group_id=23)
        bot = Mock(
            get_group_member_list=AsyncMock(
                return_value=[
                    {"user_id": 11, "card": "随风", "nickname": "云"},
                    {"user_id": 22, "card": "小雨", "nickname": "一滴水"},
                ]
            )
        )
        found = await group_reply.resolve_mention(bot, event, "林哥", aliases={11, 33})
        self.assertEqual(found, {"status": "selected", "qq": 11})
        conflict = await group_reply.resolve_mention(bot, event, "小雨", aliases={11})
        self.assertEqual(conflict["status"], "ambiguous")
        absent = await group_reply.resolve_mention(bot, event, "林哥", aliases={33})
        self.assertEqual(absent["status"], "not_found")
