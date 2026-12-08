"""Exercise the voice APIs with a simulated OneBot and HTTP transport."""

import importlib
import json
import sys
from base64 import b64encode
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch
from uuid import UUID

import httpx
from nonebot.adapters.onebot.v11 import MessageSegment, PrivateMessageEvent
from openai import AsyncOpenAI
from pydantic import SecretStr

PACKAGE = "_voice_test_subject"
modules = ModuleType(PACKAGE)
modules.__path__ = [
    str(Path(__file__).resolve().parents[1] / "awesome_bot/plugins/ai_agent")
]
sys.modules[PACKAGE] = modules
with patch("nonebot.get_plugin_config", side_effect=lambda model: model()):
    voice = importlib.import_module(f"{PACKAGE}.voice")


class VoiceTests(IsolatedAsyncioTestCase):
    def test_voice_invitation_is_addressed_to_xiaoli(self) -> None:
        for text in (
            "你能不能发语音",
            "小黎，能发条语音吗",
            "可以用语音回我吗",
            "给我发段语音听听",
            "我想听你的声音",
            "可以语音吗",
            "你能用语音吗？",
            "小黎，语音一下可以吗？",
            "这会儿方便语音吗",
        ):
            with self.subTest(text=text):
                self.assertTrue(voice.is_voice_invitation(text))
        for text in (
            "我能给你发语音吗",
            "别发语音",
            "你发语音挺方便的",
            "能用语音识别吗",
            "可以发语音通话邀请吗",
            "我可以语音吗",
            "可以语音通话吗",
        ):
            with self.subTest(text=text):
                self.assertFalse(voice.is_voice_invitation(text))

    def test_voice_denial_looks_for_capability_language(self) -> None:
        for text in (
            "这能力没开",
            "目前不支持发语音",
            "语音功能尚未启用",
            "我不会发语音",
        ):
            with self.subTest(text=text):
                self.assertTrue(voice.is_voice_capability_denial(text))
        for text in ("我在地铁上，不方便开口", "会呀，我这会儿先打字哈", "可以呀"):
            with self.subTest(text=text):
                self.assertFalse(voice.is_voice_capability_denial(text))

    async def test_napcat_transcribes_by_message_id(self) -> None:
        bot = SimpleNamespace(call_api=AsyncMock(return_value={"text": " 你好小黎 "}))
        event = PrivateMessageEvent.model_construct(message_id=17)
        segment = MessageSegment.record("voice-id")

        self.assertEqual(await voice.transcribe_voice(bot, event, segment), "你好小黎")
        bot.call_api.assert_awaited_once_with(
            "fetch_ptt_text", message_id=17, _timeout=10
        )

    async def test_openai_receives_audio_and_returns_qq_record(self) -> None:
        requests = []
        audio = b"ID3-audio-sample"

        async def route(request: httpx.Request) -> httpx.Response:
            requests.append((request.url.path, await request.aread()))
            if request.url.path.endswith("/transcriptions"):
                return httpx.Response(200, json={"text": "语音识别结果"})
            return httpx.Response(
                200, content=audio, headers={"content-type": "audio/mpeg"}
            )

        def make_client(
            *,
            base_url: str,
            api_key: str,
            timeout: float,
            max_retries: int,
        ) -> AsyncOpenAI:
            return AsyncOpenAI(
                base_url=base_url,
                api_key=api_key,
                timeout=timeout,
                max_retries=max_retries,
                http_client=httpx.AsyncClient(transport=httpx.MockTransport(route)),
            )

        bot = SimpleNamespace(
            get_record=AsyncMock(return_value={"base64": b64encode(audio).decode()}),
        )
        config = voice.VoiceConfig(
            voice_stt_provider="openai",
            voice_stt_api_key=SecretStr("test-stt"),
            voice_tts_api_key=SecretStr("test-tts"),
        )
        event = PrivateMessageEvent.model_construct(message_id=17)
        segment = MessageSegment.record("voice-id")
        with (
            patch.object(voice, "config", config),
            patch.object(voice, "AsyncOpenAI", side_effect=make_client),
        ):
            self.assertEqual(
                await voice.transcribe_voice(bot, event, segment), "语音识别结果"
            )
            speech = await voice.synthesize_voice("你好小黎")

        bot.get_record.assert_awaited_once_with(
            file="voice-id", out_format="mp3", _timeout=10
        )
        self.assertEqual(requests[0][0], "/v1/audio/transcriptions")
        self.assertIn(audio, requests[0][1])
        self.assertEqual(requests[1][0], "/v1/audio/speech")
        self.assertEqual(json.loads(requests[1][1])["voice"], "coral")
        self.assertEqual(speech, MessageSegment.record(audio))

    async def test_doubao_stream_returns_qq_record(self) -> None:
        audio_parts = [b"ID3-first", b"-next"]
        config = voice.VoiceConfig(
            voice_tts_base_url="https://openspeech.bytedance.com/api/v3/tts/unidirectional",
            voice_tts_api_key=SecretStr("test-tts"),
            voice_tts_model="seed-tts-2.0",
            voice_tts_voice="test-speaker",
        )

        async def route(request: httpx.Request) -> httpx.Response:
            self.assertEqual(str(request.url), config.voice_tts_base_url)
            self.assertEqual(request.method, "POST")
            self.assertEqual(request.headers["x-api-key"], "test-tts")
            self.assertEqual(request.headers["x-api-resource-id"], "seed-tts-2.0")
            self.assertEqual(UUID(request.headers["x-api-request-id"]).version, 4)
            self.assertEqual(
                json.loads(await request.aread()),
                {
                    "req_params": {
                        "text": "你好",
                        "speaker": "test-speaker",
                        "audio_params": {"format": "mp3"},
                    },
                },
            )
            chunks = [
                json.dumps({"code": 0, "data": b64encode(part).decode()})
                for part in audio_parts
            ]
            chunks.extend(["", json.dumps({"code": 20000000, "data": None})])
            return httpx.Response(200, text="\n".join(chunks))

        client = httpx.AsyncClient(transport=httpx.MockTransport(route))
        with (
            patch.object(voice, "config", config),
            patch.object(voice.httpx, "AsyncClient", return_value=client),
        ):
            speech = await voice.synthesize_voice("你好")

        self.assertEqual(speech, MessageSegment.record(b"".join(audio_parts)))

    async def test_doubao_stream_error_discards_partial_audio(self) -> None:
        config = voice.VoiceConfig(
            voice_tts_base_url=voice._DOUBAO_TTS_URL,
            voice_tts_api_key=SecretStr("test-tts"),
        )

        def route(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200, text='{"code":0,"data":"SUQz"}\n{"code":55000000}'
            )

        client = httpx.AsyncClient(transport=httpx.MockTransport(route))
        with (
            patch.object(voice, "config", config),
            patch.object(voice.httpx, "AsyncClient", return_value=client),
        ):
            self.assertIsNone(await voice.synthesize_voice("你好"))

    async def test_minimax_transcribes_and_synthesizes_with_one_key(self) -> None:
        audio = b"ID3-qq-audio"
        config = voice.VoiceConfig(
            minimax_enabled=True,
            minimax_api_key=SecretStr("test-minimax"),
            voice_stt_api_key=SecretStr("unused-stt"),
            voice_tts_api_key=SecretStr("unused-tts"),
        )

        async def route(request: httpx.Request) -> httpx.Response:
            self.assertEqual(request.url.host, "api.minimax.cn")
            self.assertEqual(request.headers["authorization"], "Bearer test-minimax")
            body = await request.aread()
            if request.url.path == "/v1/speech_to_text":
                self.assertIn(audio, body)
                self.assertIn(b"asr-1.0", body)
                return httpx.Response(200, json={"text": "你好"})
            self.assertEqual(request.url.path, "/v1/t2a_v2")
            payload = json.loads(body)
            self.assertEqual(payload["model"], "speech-2.8-turbo")
            self.assertEqual(
                payload["voice_setting"]["voice_id"], config.minimax_tts_voice
            )
            return httpx.Response(
                200,
                json={
                    "base_resp": {"status_code": 0},
                    "data": {"audio": audio.hex()},
                },
            )

        client = httpx.AsyncClient
        bot = SimpleNamespace(
            get_record=AsyncMock(return_value={"base64": b64encode(audio).decode()}),
        )
        event = PrivateMessageEvent.model_construct(message_id=17)
        with (
            patch.object(voice, "config", config),
            patch.object(
                voice.httpx,
                "AsyncClient",
                side_effect=lambda **kwargs: client(
                    transport=httpx.MockTransport(route),
                    **kwargs,
                ),
            ),
        ):
            transcript = await voice.transcribe_voice(
                bot, event, MessageSegment.record("id")
            )
            speech = await voice.synthesize_voice("你好")

        self.assertEqual(transcript, "你好")
        self.assertEqual(speech, MessageSegment.record(audio))

    async def test_empty_tts_key_and_expired_budget_skip_synthesis(self) -> None:
        with patch.object(voice, "AsyncOpenAI") as client:
            self.assertIsNone(await voice.synthesize_voice("你好"))
            with patch.object(voice.config, "voice_tts_api_key", SecretStr("test")):
                self.assertIsNone(await voice.synthesize_voice("你好", timeout=0))
            client.assert_not_called()
