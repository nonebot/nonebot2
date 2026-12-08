"""Transcribe OneBot voice messages and synthesize QQ voice replies."""

import asyncio
import json
import re
from base64 import b64decode
from typing import Literal
from uuid import uuid4

import httpx
from nonebot import get_plugin_config, logger
from nonebot.adapters.onebot.v11 import Bot, MessageEvent, MessageSegment
from nonebot.adapters.onebot.v11.exception import OneBotV11AdapterException
from openai import APIError, AsyncOpenAI
from pydantic import Field, SecretStr

from .minimax import MiniMaxConfig

VOICE_COMMAND = "/语音"
VOICE_TEXT_FALLBACK = "我这会儿先打字哈"
_VOICE_INVITATION = re.compile(
    r"^(?:小黎[，、,：:\s]*)?(?:你\s*)?(?:(?:现在|今天|这会儿|这次)\s*)?"
    r"(?:"
    r"(?:(?P<request>请|能不能|可不可以|能否|可以|能|会不会|会|愿意)\s*(?:你\s*)?)?"
    r"(?:(?:给我)?发(?:给我)?(?:一?[条段个]|点)?语音(?![识转通电包功])"
    r"|(?:给我)?(?:用)?语音[回说聊])"
    r"|(?P<listen>(?:我)?想听你(?:的声音|说句话|发(?:一?[条段个])?语音|用语音))"
    r"|(?P<short>(?:(?:能不能|可不可以|可以|能|方便|要不要)\s*(?:用)?语音(?:一下)?"
    r"|(?:用)?语音(?:一下)?\s*(?:可以|方便|行))(?:吗|嘛|么|吧)?[\s。！？?!]*$)"
    r")"
)
_VOICE_INVITATION_SUFFIXES = (
    "吗",
    "嘛",
    "么",
    "吧",
    "呀",
    "呗",
    "好吗",
    "行吗",
    "可以吗",
    "听听",
    "给我",
    "我",
    "一下",
    "两句",
    "说说",
    "念",
    "消息",
    "，",
    ",",
    "。",
    "！",
    "!",
    "？",
    "?",
)
_VOICE_CAPABILITY_DENIAL = re.compile(
    r"(?:功能|能力|权限|语音服务|语音回复|TTS)[^。！？!?\n]{0,8}"
    r"(?:没(?:有)?(?:开|启用|配置)|未(?:开|启用|配置)|未激活|用不了|不可用|关闭)"
    r"|(?:没有|不支持|不具备|没开)[^。！？!?\n]{0,8}"
    r"(?:发语音|语音条|语音功能|语音服务|这个能力|这项能力|这个功能)"
    r"|(?:不会|不能|没法)(?:给你|用|发(?:送)?)?语音"
    r"|(?:发不了语音|语音发不出去)",
    re.IGNORECASE,
)
_MAX_AUDIO_BYTES = 4 * 1024 * 1024
_MAX_BASE64_LENGTH = 4 * ((_MAX_AUDIO_BYTES + 2) // 3)
_MAX_SPEECH_CHARACTERS = 4096
_DOUBAO_TTS_URL = "https://openspeech.bytedance.com/api/v3/tts/unidirectional"
_DOUBAO_STREAM_FINISHED = 20_000_000


class VoiceConfig(MiniMaxConfig):
    voice_stt_provider: Literal["napcat", "openai", "off"] = "napcat"
    voice_stt_base_url: str = "https://api.openai.com/v1"
    voice_stt_api_key: SecretStr = SecretStr("")
    voice_stt_model: str = "gpt-4o-mini-transcribe"
    voice_tts_base_url: str = "https://api.openai.com/v1"
    voice_tts_api_key: SecretStr = SecretStr("")
    voice_tts_model: str = "gpt-4o-mini-tts"
    voice_tts_voice: str = "coral"
    voice_reply_mode: Literal["auto", "voice_input", "always", "command"] = (
        "voice_input"
    )
    voice_auto_reply_chance: float = Field(default=0.04, ge=0, le=1)
    voice_timeout_seconds: float = Field(default=10.0, ge=1, le=60)


config = get_plugin_config(VoiceConfig)


class VoiceNotUnderstoodError(Exception):
    """The batch only contained voice messages that could not be transcribed."""


def voice_segment(event: MessageEvent) -> MessageSegment | None:
    return next((seg for seg in event.original_message if seg.type == "record"), None)


def is_voice_command(text: str) -> bool:
    return text.split(maxsplit=1)[:1] == [VOICE_COMMAND]


def is_voice_invitation(text: str) -> bool:
    text = text.lstrip()
    match = _VOICE_INVITATION.match(text)
    if match is None:
        return False
    tail = text[match.end() :].lstrip()
    return bool(match["request"] or match["listen"] or match["short"]) or (
        not tail or tail.startswith(_VOICE_INVITATION_SUFFIXES)
    )


def is_voice_capability_denial(text: str) -> bool:
    return _VOICE_CAPABILITY_DENIAL.search(text) is not None


async def _read_record(bot: Bot, segment: MessageSegment) -> bytes | None:
    file_id = segment.data.get("file_id") or segment.data.get("file")
    if not isinstance(file_id, str) or not file_id:
        return None
    # QQ 上报的是文件 ID。只把标识交给 NapCat，忽略消息里的 URL 和本地路径。
    if any(char in file_id for char in (":", "\\")) or file_id.startswith("/"):
        return None
    file_size = segment.data.get("file_size")
    if str(file_size).isdecimal() and int(file_size) > _MAX_AUDIO_BYTES:
        return None
    result = await bot.get_record(
        file=file_id,
        out_format="mp3",
        _timeout=config.voice_timeout_seconds,
    )
    encoded = result.get("base64") if isinstance(result, dict) else None
    if not isinstance(encoded, str) or not 0 < len(encoded) <= _MAX_BASE64_LENGTH:
        return None
    audio = b64decode(encoded, validate=True)
    return audio if 0 < len(audio) <= _MAX_AUDIO_BYTES else None


async def _api_transcription(bot: Bot, segment: MessageSegment) -> str | None:
    key = config.minimax_api_key if config.minimax_enabled else config.voice_stt_api_key
    api_key = key.get_secret_value()
    if not api_key or not (audio := await _read_record(bot, segment)):
        return None
    if config.minimax_enabled:
        async with httpx.AsyncClient(timeout=config.voice_timeout_seconds) as client:
            response = await client.post(
                f"{config.minimax_base_url}/v1/speech_to_text",
                headers=config.minimax_headers(),
                data={"model": config.minimax_stt_model, "response_format": "json"},
                files={"file": ("voice.mp3", audio, "audio/mpeg")},
            )
            response.raise_for_status()
            payload = response.json()
        text = payload.get("text") if isinstance(payload, dict) else None
        return (text.strip() or None) if isinstance(text, str) else None
    async with AsyncOpenAI(
        base_url=config.voice_stt_base_url,
        api_key=api_key,
        timeout=config.voice_timeout_seconds,
        max_retries=0,
    ) as client:
        result = await client.audio.transcriptions.create(
            file=("voice.mp3", audio, "audio/mpeg"),
            model=config.voice_stt_model,
            response_format="json",
        )
    return result.text.strip() or None


async def transcribe_voice(
    bot: Bot,
    event: MessageEvent,
    segment: MessageSegment,
) -> str | None:
    try:
        if config.minimax_enabled or config.voice_stt_provider == "openai":
            return await asyncio.wait_for(
                _api_transcription(bot, segment),
                timeout=config.voice_timeout_seconds,
            )
        if config.voice_stt_provider == "napcat":
            result = await bot.call_api(
                "fetch_ptt_text",
                message_id=event.message_id,
                _timeout=config.voice_timeout_seconds,
            )
            text = result.get("text") if isinstance(result, dict) else None
            if isinstance(text, str):
                return text.strip() or None
    except (
        APIError,
        httpx.HTTPError,
        OneBotV11AdapterException,
        ValueError,
        asyncio.TimeoutError,
    ) as exc:
        logger.warning("语音转文字失败 ({})", type(exc).__name__)
    return None


async def _minimax_speech(text: str) -> bytes:
    async with httpx.AsyncClient(timeout=config.voice_timeout_seconds) as client:
        response = await client.post(
            f"{config.minimax_base_url}/v1/t2a_v2",
            headers=config.minimax_headers(),
            json={
                "model": config.minimax_tts_model,
                "text": text,
                "stream": False,
                "output_format": "hex",
                "voice_setting": {"voice_id": config.minimax_tts_voice},
                "audio_setting": {"format": "mp3"},
            },
        )
        response.raise_for_status()
        payload = response.json()
    status = payload["base_resp"]["status_code"]
    if type(status) is not int:
        raise ValueError
    if status != 0:
        logger.warning("MiniMax 语音合成失败（服务错误码 {}）", status)
        return b""
    encoded = payload["data"]["audio"]
    if not isinstance(encoded, str) or len(encoded) > 2 * _MAX_AUDIO_BYTES:
        return b""
    return bytes.fromhex(encoded)


async def _doubao_speech(text: str, api_key: str) -> bytes:
    headers = {
        "X-Api-Key": api_key,
        "X-Api-Resource-Id": config.voice_tts_model,
        "X-Api-Request-Id": str(uuid4()),
    }
    payload = {
        "req_params": {
            "text": text,
            "speaker": config.voice_tts_voice,
            "audio_params": {"format": "mp3"},
        },
    }
    audio = bytearray()
    async with (
        httpx.AsyncClient(timeout=config.voice_timeout_seconds) as client,
        client.stream(
            "POST", _DOUBAO_TTS_URL, headers=headers, json=payload
        ) as response,
    ):
        response.raise_for_status()
        async for line in response.aiter_lines():
            if not line.strip():
                continue
            chunk = json.loads(line)
            code = chunk.get("code") if isinstance(chunk, dict) else None
            if type(code) is not int:
                raise ValueError
            if code not in (0, _DOUBAO_STREAM_FINISHED):
                logger.warning("豆包语音合成失败（服务错误码 {}）", code)
                return b""
            encoded = chunk.get("data")
            if encoded is not None:
                if not isinstance(encoded, str) or len(encoded) > _MAX_BASE64_LENGTH:
                    raise ValueError
                audio.extend(b64decode(encoded, validate=True))
                if len(audio) > _MAX_AUDIO_BYTES:
                    return b""
            if code == _DOUBAO_STREAM_FINISHED:
                break
    return bytes(audio)


async def _openai_speech(text: str, api_key: str) -> bytes:
    async with AsyncOpenAI(
        base_url=config.voice_tts_base_url,
        api_key=api_key,
        timeout=config.voice_timeout_seconds,
        max_retries=0,
    ) as client:
        result = await client.audio.speech.create(
            model=config.voice_tts_model,
            voice=config.voice_tts_voice,
            input=text,
            response_format="mp3",
        )
        return result.content


async def _synthesize_speech(text: str, api_key: str) -> MessageSegment | None:
    if config.minimax_enabled:
        audio = await _minimax_speech(text)
    elif config.voice_tts_base_url.rstrip("/") == _DOUBAO_TTS_URL:
        audio = await _doubao_speech(text, api_key)
    else:
        audio = await _openai_speech(text, api_key)
    if not 0 < len(audio) <= _MAX_AUDIO_BYTES:
        return None
    return MessageSegment.record(audio)


async def synthesize_voice(
    text: str,
    *,
    timeout: float | None = None,
) -> MessageSegment | None:
    """在回复剩余预算内合成 QQ 语音，返回 None 时由调用方处理文字回复。"""
    key = config.minimax_api_key if config.minimax_enabled else config.voice_tts_api_key
    api_key = key.get_secret_value()
    if not api_key or not 0 < len(text) <= _MAX_SPEECH_CHARACTERS:
        return None
    if timeout is None:
        timeout = config.voice_timeout_seconds
    if timeout <= 0:
        return None
    try:
        return await asyncio.wait_for(
            _synthesize_speech(text, api_key),
            timeout=min(timeout, config.voice_timeout_seconds),
        )
    except httpx.HTTPStatusError as exc:
        logger.warning(
            "语音合成失败，改用文字回复（HTTP {}）", exc.response.status_code
        )
        return None
    except (
        APIError,
        httpx.HTTPError,
        KeyError,
        TypeError,
        ValueError,
        asyncio.TimeoutError,
    ) as exc:
        logger.warning("语音合成失败，改用文字回复 ({})", type(exc).__name__)
        return None
