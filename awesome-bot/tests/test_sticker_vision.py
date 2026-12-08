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

import av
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
    def test_native_face_uses_the_name_from_the_received_payload(self) -> None:
        direct = {"id": 53, "raw": {"faceText": None}, "faceText": "/蛋糕"}
        for data, expected in (
            ({"id": 351, "raw": {"faceText": "[敲敲]"}}, "[QQ表情：敲敲]"),
            (direct, "[QQ表情：蛋糕]"),
            ({"id": 9, "raw": {"faceText": None}}, "[QQ表情]"),
        ):
            with self.subTest(data=data):
                self.assertEqual(stickers.media_hint("face", data), expected)

    def test_static_and_animated_images_are_encoded_as_ordered_frames(self) -> None:
        colors = [(255, 0, 0), (0, 255, 0), (0, 0, 255)]
        jpeg_tolerance = 6
        frames = [Image.new("RGB", (64, 64), color) for color in colors]
        for fmt in ("PNG", "GIF", "WEBP"):
            with self.subTest(format=fmt), BytesIO() as source:
                animation = fmt != "PNG"
                frames[0].save(
                    source,
                    fmt,
                    save_all=animation,
                    append_images=frames[1:] if animation else [],
                    duration=100,
                )
                urls = vision._image_urls(source.getvalue())
            self.assertEqual(len(urls), len(frames) if animation else 1)
            for url, expected in zip(urls, colors, strict=animation):
                prefix, encoded = url.split(",", 1)
                self.assertEqual(prefix, "data:image/jpeg;base64")
                with Image.open(BytesIO(b64decode(encoded))) as frame:
                    pixel = frame.getpixel((32, 32))
                    self.assertTrue(
                        all(
                            abs(value - target) <= jpeg_tolerance
                            for value, target in zip(pixel, expected, strict=True)
                        )
                    )

    def test_small_sticker_is_enlarged_without_stretching(self) -> None:
        url = vision._jpeg_url(Image.new("RGB", (128, 64), "blue"))
        with Image.open(BytesIO(b64decode(url.split(",", 1)[1]))) as frame:
            self.assertEqual(frame.size, (vision._FRAME_SIZE, vision._FRAME_SIZE // 2))

    async def test_napcat_cache_path_works_without_base64(self) -> None:
        with TemporaryDirectory() as directory:
            path = Path(directory) / "image.gif"
            Image.new("RGB", (8, 8), "red").save(path)
            bot = Mock(get_image=AsyncMock(return_value={"file": str(path)}))
            image = MessageSegment("image", {"file": "opaque.gif"})
            self.assertEqual(await vision._read_qq_media(bot, image), path.read_bytes())

    async def test_market_stickers_can_fetch_image_using_emoji_id(self) -> None:
        emoji_id = "0123456789abcdef" * 2
        image = MessageSegment("mface", {"emoji_id": emoji_id, "summary": "拍手"})
        bot = Mock(get_image=AsyncMock())
        with patch.object(
            vision,
            "_download",
            AsyncMock(return_value=b"GIF89a"),
        ) as read:
            self.assertEqual(await vision._read_qq_media(bot, image), b"GIF89a")
        self.assertTrue(read.await_args.args[0].endswith(f"/01/{emoji_id}/raw300.gif"))
        bot.get_image.assert_not_awaited()

    def test_quoted_market_sticker_is_available_for_visual_recognition(self) -> None:
        image = MessageSegment("mface", {"emoji_id": "emoji", "summary": "拍手"})
        event = PrivateMessageEvent.model_construct(
            original_message=Message("这个在干嘛"),
            reply=Mock(message=Message(image)),
        )
        self.assertEqual(stickers.visual_segments(event), [image])

    async def test_native_face_id_loads_pixels_from_the_configured_assets(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for number, color in ((17, "green"), (604, "blue")):
                path = root / f"{number}.png"
                Image.new("RGB", (16, 16), color).save(path)
                with patch.object(vision.config, "qq_face_asset_dir", new=directory):
                    data = await vision._read_qq_media(
                        Mock(),
                        MessageSegment.face(number),
                    )
                self.assertEqual(data, path.read_bytes())

    def test_video_frames_come_from_different_times_in_the_clip(self) -> None:
        colors = [(255, 0, 0), (0, 255, 0), (0, 0, 255)]
        with BytesIO() as output:
            with av.open(output, "w", format="mp4") as video:
                stream = video.add_stream("mpeg4", rate=5)
                stream.width = stream.height = 64
                stream.pix_fmt = "yuv420p"
                for color in colors:
                    for _ in range(5):
                        image = Image.new("RGB", (64, 64), color)
                        for packet in stream.encode(av.VideoFrame.from_image(image)):
                            video.mux(packet)
                for packet in stream.encode():
                    video.mux(packet)
            urls = vision._video_urls(output.getvalue())
        dominant_channels = []
        for url in urls:
            with Image.open(BytesIO(b64decode(url.split(",", 1)[1]))) as frame:
                pixel = frame.getpixel((32, 32))
                dominant_channels.append(pixel.index(max(pixel)))
        self.assertEqual(dominant_channels[0], 0)
        self.assertIn(1, dominant_channels)
        self.assertEqual(dominant_channels[-1], 2)

    async def test_video_uses_the_napcat_file_api(self) -> None:
        with TemporaryDirectory() as directory:
            path = Path(directory) / "clip.mp4"
            path.write_bytes(b"test clip")
            bot = Mock(get_file=AsyncMock(return_value={"file": str(path)}))
            clip = MessageSegment("video", {"file_id": "clip.mp4"})
            self.assertEqual(await vision._read_qq_media(bot, clip), b"test clip")
        self.assertEqual(bot.get_file.await_args.kwargs["file"], "clip.mp4")
