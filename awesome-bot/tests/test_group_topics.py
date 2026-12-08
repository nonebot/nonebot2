"""Test how group messages are batched and selected for proactive replies."""

import asyncio
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase

from nonebot.adapters.onebot.v11 import GroupMessageEvent, Message, MessageSegment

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
        self.assertEqual(topic.recent_messages(), [])

    async def test_keeps_a_bounded_new_batch_while_the_quote_is_being_decided(
        self,
    ) -> None:
        topic = group_reply.GroupTopic()
        topic.opened_at -= 3
        topic.add(GroupMessageEvent.model_construct(message_id=1, time=1))
        first_batch = await topic.collect()

        for index in range(2, 12):
            topic.add(GroupMessageEvent.model_construct(message_id=index, time=index))

        self.assertEqual([event.message_id for event in first_batch], [1])
        self.assertEqual(
            [event.message_id for event in topic.recent_messages()], list(range(4, 12))
        )


class TopicReplyTests(TestCase):
    def test_requires_a_valid_candidate_and_explicit_join(self) -> None:
        first = GroupMessageEvent.model_construct(self_id=123, message_id=10)
        second = GroupMessageEvent.model_construct(self_id=123, message_id=11)
        candidates = [first, second]
        self.assertEqual(
            group_reply.parse_topic_reply(
                "<JOIN:INTEREST:2:PUBLIC> 这题我遇到过。",
                candidates,
                allowed={1},
                followups=set(),
            ),
            group_reply.GroupTopicReply(second, "这题我遇到过。", "INTEREST"),
        )
        for text in (
            "你好",
            "<NO_REPLY>",
            "<JOIN:INTEREST:0:PUBLIC> 哈哈",
            "<JOIN:INTEREST:3:PUBLIC> 哈哈",
            "<JOIN:INTEREST:2:PUBLIC>",
            "<JOIN:INTEREST:1:PUBLIC> 别人的对话",
            "<JOIN:FOLLOW_UP:2:123> 这个人刚没跟我聊",
            "<JOIN:ABOUT_ME:2:888> 这句是在跟另一个人聊",
            "<JOIN:INTEREST:2> 还没判断在跟谁说",
            "<JOIN:OTHER:2:PUBLIC> 未知意图",
        ):
            with self.subTest(text=text):
                self.assertIsNone(
                    group_reply.parse_topic_reply(
                        text,
                        candidates,
                        allowed={1},
                        followups=set(),
                    )
                )

    def test_only_real_followups_bypass_the_topic_cooldown(self) -> None:
        event = GroupMessageEvent.model_construct(self_id=123, message_id=10)
        self.assertEqual(
            group_reply.parse_topic_reply(
                "<JOIN:FOLLOW_UP:1:123> 第二种可以先看引用。",
                [event],
                allowed={0},
                followups={0},
                followups_only=True,
            ),
            group_reply.GroupTopicReply(event, "第二种可以先看引用。", "FOLLOW_UP"),
        )
        self.assertIsNone(
            group_reply.parse_topic_reply(
                "<JOIN:ABOUT_ME:1:PUBLIC> 这是我的资料助手。",
                [event],
                allowed={0},
                followups={0},
                followups_only=True,
            )
        )

    def test_group_call_preserves_its_intent_for_an_eligible_target(self) -> None:
        text = Message("你们怎么都潜水啦")
        call = GroupMessageEvent.model_construct(message_id=10, original_message=text)
        broadcast = call.model_copy(
            update={
                "original_message": MessageSegment.at("all") + text,
            }
        )
        reply = "<JOIN:GROUP_CALL:1:PUBLIC>我在呢"
        self.assertEqual(
            group_reply.parse_topic_reply(reply, [call], allowed={0}, followups=set()),
            group_reply.GroupTopicReply(call, "我在呢", "GROUP_CALL"),
        )
        self.assertIsNone(
            group_reply.parse_topic_reply(
                reply,
                [broadcast],
                allowed={0},
                followups=set(),
            )
        )


class AudienceTests(TestCase):
    def test_message_structure_and_text_help_decide_who_is_being_addressed(
        self,
    ) -> None:
        for text, at, quote, expected in (
            ("你怎么看", 123, None, "direct"),
            ("那第二种呢", None, 123, "direct"),
            ("小黎在吗", None, None, "direct"),
            ("你把日志给我吧", 555, None, "other"),
            ("好，那你改完再叫我", None, 555, "other"),
            ("让小黎也帮我们看看日志吧", 555, None, "mixed"),
            ("我贴张图，大家怎么看", 555, None, "mixed"),
            ("小黎，这个日志你能看下吗", 555, None, "direct"),
            ("小黎说的那种缓存还挺好用", None, None, "open"),
            ("阿明复述了一句：『小黎，你来一下』", None, None, "open"),
            ("那第二种呢", None, None, "open"),
            ("哈哈哈😂", None, None, "noise"),
        ):
            with self.subTest(text=text, at=at, quote=quote):
                message = Message(text)
                original = MessageSegment.at(at) + message if at else message
                reply = (
                    SimpleNamespace(sender=SimpleNamespace(user_id=quote))
                    if quote
                    else None
                )
                event = GroupMessageEvent.model_construct(
                    self_id=123,
                    user_id=888,
                    group_id=100,
                    message=message,
                    original_message=original,
                    reply=reply,
                )
                self.assertEqual(group_reply.group_message_audience(event), expected)
