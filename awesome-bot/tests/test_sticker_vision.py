"""Verify QQ image retrieval and visual frames without external services."""

import importlib
import sys
from base64 import b64decode
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import ModuleType
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

from nonebot.adapters.onebot.v11 import Message, MessageSegment, PrivateMessageEvent
from PIL import Image

PACKAGE = "_sticker_vision_subject"
package = ModuleType(PACKAGE)
package.__path__ = [
    str(Path(__file__).resolve().parents[1] / "awesome_bot/plugins/ai_agent")
]
sys.modules[PACKAGE] = package
with patch("nonebot.get_plugin_config", side_effect=lambda model: model()):
    vision = importlib.import_module(f"{PACKAGE}.sticker_vision")
    stickers = importlib.import_module(f"{PACKAGE}.stickers")


class StickerVisionTests(IsolatedAsyncioTestCase):
    def test_static_and_animated_images_are_encoded_as_ordered_frames(self) -> None:
        colors = [(255, 0, 0), (0, 255, 0), (0, 0, 255)]
        jpeg_tolerance = 6
        frames = [Image.new("RGB", (64, 64), color) for color in colors]
        for fmt in ("PNG", "GIF", "WEBP"):
            with self.subTest(format=fmt), BytesIO() as source:
                animation = fmt != "PNG"
                frames[0].save(
                    source, fmt, save_all=animation,
                    append_images=frames[1:] if animation else [], duration=100,
                )
                urls = vision._image_urls(source.getvalue())
            self.assertEqual(len(urls), len(frames) if animation else 1)
            for url, expected in zip(urls, colors, strict=animation):
                prefix, encoded = url.split(",", 1)
                self.assertEqual(prefix, "data:image/jpeg;base64")
                with Image.open(BytesIO(b64decode(encoded))) as frame:
                    pixel = frame.getpixel((32, 32))
                    self.assertTrue(all(
                        abs(value - target) <= jpeg_tolerance
                        for value, target in zip(pixel, expected, strict=True)
                    ))

    async def test_napcat_cache_path_works_without_base64(self) -> None:
        with TemporaryDirectory() as directory:
            path = Path(directory) / "image.gif"
            Image.new("RGB", (8, 8), "red").save(path)
            bot = Mock(get_image=AsyncMock(return_value={"file": str(path)}))
            image = MessageSegment("image", {"file": "opaque.gif"})
            self.assertEqual(await vision._read_qq_image(bot, image), path.read_bytes())

    async def test_market_stickers_can_fetch_image_using_emoji_id(self) -> None:
        emoji_id = "0123456789abcdef" * 2
        image = MessageSegment("mface", {"emoji_id": emoji_id, "summary": "拍手"})
        bot = Mock(get_image=AsyncMock())
        with patch.object(
            vision, "_download", AsyncMock(return_value=b"GIF89a"),
        ) as read:
            self.assertEqual(await vision._read_qq_image(bot, image), b"GIF89a")
        self.assertTrue(read.await_args.args[0].endswith(f"/01/{emoji_id}/raw300.gif"))
        bot.get_image.assert_not_awaited()

    def test_quoted_market_sticker_is_available_for_visual_recognition(self) -> None:
        image = MessageSegment("mface", {"emoji_id": "emoji", "summary": "拍手"})
        event = PrivateMessageEvent.model_construct(
            original_message=Message("这个在干嘛"),
            reply=Mock(message=Message(image)),
        )
        self.assertEqual(stickers.visual_segments(event), [image])
