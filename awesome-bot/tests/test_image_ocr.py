"""Exercise NapCat OCR routing with simulated image and OCR responses."""

from pathlib import Path
from runpy import run_path
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from nonebot.adapters.onebot.v11 import Message, MessageSegment, PrivateMessageEvent

MODULE = (
    Path(__file__).resolve().parents[1]
    / "awesome_bot/plugins/ai_agent/media/image_ocr.py"
)


class ImageOCRTests(IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        with patch("nonebot.get_plugin_config", side_effect=lambda model: model()):
            self.ocr = run_path(str(MODULE))

    async def test_reads_text_from_the_napcat_image_path(self) -> None:
        image = MessageSegment.image("qq-screenshot.png")
        path = r"C:\NapCat\temp\qq-screenshot.png"
        bot = SimpleNamespace(
            get_image=AsyncMock(return_value={"file": path, "file_size": "1024"}),
            call_api=AsyncMock(
                return_value={
                    "texts": [
                        {"text": " 订单状态 "},
                        {"text": "已发货"},
                        {"text": None},
                    ]
                }
            ),
        )

        text = await self.ocr["recognize_image_text"](bot, image)

        self.assertEqual(text, "订单状态\n已发货")
        bot.get_image.assert_awaited_once_with(file="qq-screenshot.png")
        bot.call_api.assert_awaited_once_with("ocr_image", image=path)

    async def test_rejects_file_paths_and_urls_from_message_segments(self) -> None:
        bot = SimpleNamespace(get_image=AsyncMock(), call_api=AsyncMock())
        for value in (r"C:\Users\me\local.png", "https://example.com/remote.png"):
            image = MessageSegment.image(value)
            self.assertIsNone(await self.ocr["recognize_image_text"](bot, image))
        bot.get_image.assert_not_awaited()
        bot.call_api.assert_not_awaited()

    async def test_reads_three_quoted_images_and_keeps_them_on_the_current_event(
        self,
    ) -> None:
        images = Message(MessageSegment.image(f"screenshot-{i}.png") for i in range(4))
        event = PrivateMessageEvent.model_construct(
            message_id=15,
            original_message=Message("帮我看图"),
            reply=SimpleNamespace(message=images),
        )
        bot = SimpleNamespace(
            get_image=AsyncMock(return_value={"base64": "aW1hZ2U="}),
            call_api=AsyncMock(
                side_effect=[
                    [{"text": "第一张"}],
                    {"texts": []},
                    {"texts": [{"text": "第三张"}]},
                ]
            ),
        )

        notes = await self.ocr["collect_image_text"](bot, [event])

        self.assertEqual(
            notes, {15: "[第 1 张图片 OCR]\n第一张\n[第 3 张图片 OCR]\n第三张"}
        )
        self.assertEqual(bot.get_image.await_count, 3)
        self.assertTrue(
            all(
                call.kwargs == {"image": "base64://aW1hZ2U="}
                for call in bot.call_api.await_args_list
            )
        )
