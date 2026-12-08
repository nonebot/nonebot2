"""Test how group messages are batched and selected for proactive replies."""

import asyncio
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from unittest import IsolatedAsyncioTestCase, TestCase

from nonebot.adapters.onebot.v11 import GroupMessageEvent

SOURCE = (
    Path(__file__).resolve().parents[1] / "awesome_bot/plugins/ai_agent/group_reply.py"
)
SPEC = spec_from_file_location("_group_topics_subject", SOURCE)
assert SPEC is not None and SPEC.loader is not None
group_reply = module_from_spec(SPEC)
SPEC.loader.exec_module(group_reply)


class TopicBatchTests(IsolatedAsyncioTestCase):
    async def test_continuous_chat_keeps_recent_messages_and_stops_at_deadline(
        self,
    ) -> None:
        topic = group_reply.GroupTopic()
        topic.opened_at -= 3
        for index in range(12):
            topic.add(GroupMessageEvent.model_construct(message_id=index, time=index))

        batch = await asyncio.wait_for(topic.collect(), timeout=0.1)
        self.assertEqual([event.message_id for event in batch], list(range(4, 12)))
        topic.add(GroupMessageEvent.model_construct(message_id=12, time=12))
        self.assertEqual(topic.events[-1].message_id, 11)

    async def test_counts_new_messages_without_recounting_the_latest_message(
        self,
    ) -> None:
        first_state = {}
        for message_id, stamp, state in (
            (10, 42, first_state),
            (11, 43, {}),
            (11, 43, {}),
            (12, 41, {}),
        ):
            event = GroupMessageEvent.model_construct(
                self_id=123,
                group_id=456,
                message_id=message_id,
                time=stamp,
            )
            await group_reply.track_group_activity(event, state)
        self.assertEqual(group_reply.group_activity_revision(first_state), 1)


class TopicReplyTests(TestCase):
    def test_requires_a_valid_candidate_and_explicit_join(self) -> None:
        first = GroupMessageEvent.model_construct(message_id=10)
        second = GroupMessageEvent.model_construct(message_id=11)
        candidates = [first, second]
        self.assertEqual(
            group_reply.parse_topic_reply("<JOIN:2> 这题我遇到过。", candidates),
            (second, "这题我遇到过。"),
        )
        for text in (
            "你好",
            "<NO_REPLY>",
            "<JOIN:0> 哈哈",
            "<JOIN:3> 哈哈",
            "<JOIN:1>",
        ):
            with self.subTest(text=text):
                self.assertIsNone(group_reply.parse_topic_reply(text, candidates))
