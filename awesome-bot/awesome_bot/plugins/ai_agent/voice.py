"""Transcribe OneBot voice messages and synthesize QQ voice replies."""

import asyncio
from base64 import b64decode
from typing import Literal

from nonebot import get_plugin_config, logger
from nonebot.adapters.onebot.v11 import Bot, MessageEvent, MessageSegment
from nonebot.adapters.onebot.v11.exception import OneBotV11AdapterException
from openai import APIError, AsyncOpenAI
from pydantic import BaseModel, Field, SecretStr

VOICE_COMMAND = "/语音"
_MAX_AUDIO_BYTES = 4 * 1024 * 1024
_MAX_BASE64_LENGTH = 4 * ((_MAX_AUDIO_BYTES + 2) // 3)
_MAX_SPEECH_CHARACTERS = 4096


class VoiceConfig(BaseModel):
    voice_stt_provider: Literal["napcat", "openai", "off"] = "napcat"
    voice_stt_base_url: str = "https://api.openai.com/v1"
    voice_stt_api_key: SecretStr = SecretStr("")
    voice_stt_model: str = "gpt-4o-mini-transcribe"
    voice_tts_base_url: str = "https://api.openai.com/v1"
    voice_tts_api_key: SecretStr = SecretStr("")
    voice_tts_model: str = "gpt-4o-mini-tts"
    voice_tts_voice: str = "coral"
    voice_reply_mode: Literal["voice_input", "always", "command"] = "voice_input"
    voice_timeout_seconds: float = Field(default=10.0, ge=1, le=60)


config = get_plugin_config(VoiceConfig)


class VoiceNotUnderstoodError(Exception):
    """The batch only contained voice messages that could not be transcribed."""


def voice_segment(event: MessageEvent) -> MessageSegment | None:
    return next((seg for seg in event.original_message if seg.type == "record"), None)


def is_voice_command(text: str) -> bool:
    return text.split(maxsplit=1)[:1] == [VOICE_COMMAND]


async def _openai_transcription(bot: Bot, segment: MessageSegment) -> str | None:
    api_key = config.voice_stt_api_key.get_secret_value()
    file_id = segment.data.get("file_id") or segment.data.get("file")
    if not api_key or not isinstance(file_id, str) or not file_id:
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
    if not 0 < len(audio) <= _MAX_AUDIO_BYTES:
        return None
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
        if config.voice_stt_provider == "openai":
            return await asyncio.wait_for(
                _openai_transcription(bot, segment),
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
        OneBotV11AdapterException,
        ValueError,
        asyncio.TimeoutError,
    ) as exc:
        logger.warning("语音转文字失败 ({})", type(exc).__name__)
    return None


async def _synthesize_speech(text: str, api_key: str) -> MessageSegment | None:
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
    audio = result.content
    if not 0 < len(audio) <= _MAX_AUDIO_BYTES:
        return None
    return MessageSegment.record(audio)


async def synthesize_voice(
    text: str,
    *,
    timeout: float | None = None,
) -> MessageSegment | None:
    api_key = config.voice_tts_api_key.get_secret_value()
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
    except (APIError, ValueError, asyncio.TimeoutError) as exc:
        logger.warning("语音合成失败，改用文字回复 ({})", type(exc).__name__)
        return None
