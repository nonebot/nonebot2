"""QQ commands for MiniMax image and video generation."""

import asyncio
from base64 import b64decode
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

import httpx
from nonebot import get_driver, get_plugin_config, logger, on_command
from nonebot.adapters.onebot.v11 import (
    Bot,
    Message,
    MessageEvent,
    MessageSegment,
    PrivateMessageEvent,
)
from nonebot.adapters.onebot.v11.exception import ActionFailed
from nonebot.matcher import Matcher
from nonebot.params import CommandArg

from .minimax import MiniMaxConfig

config = get_plugin_config(MiniMaxConfig)
_POLL_SECONDS = 10
_VIDEO_WAIT_SECONDS = 15 * 60
_ACTIVE: set[tuple[str, int]] = set()


async def _image(client: httpx.AsyncClient, prompt: str) -> MessageSegment:
    response = await client.post(
        "/v1/images/generations",
        json={
            "model": config.minimax_image_model,
            "prompt": prompt,
            "n": 1,
            "size": "1024x1024",
            "response_format": "b64_json",
        },
        timeout=600,
    )
    response.raise_for_status()
    encoded = response.json()["data"][0]["b64_json"]
    return MessageSegment.image(b64decode(encoded, validate=True))


async def _create_video(client: httpx.AsyncClient, prompt: str) -> str:
    response = await client.post(
        "/v2/video_generation",
        json={
            "model": config.minimax_video_model,
            "content": [{"type": "text", "text": prompt}],
            "resolution": "768P",
            "duration": 5,
            "ratio": "16:9",
        },
    )
    response.raise_for_status()
    task_id = response.json()["task_id"]
    if not _is_task_id(task_id):
        raise ValueError
    return task_id


def _is_task_id(value: object) -> bool:
    return isinstance(value, str) and value.isascii() and value.isdecimal()


async def _video_status(client: httpx.AsyncClient, task_id: str) -> tuple[str, str]:
    response = await client.get(f"/v2/query/video_generation/{task_id}")
    response.raise_for_status()
    task = response.json()["task"]
    status = task["status"]
    if status != "succeeded":
        return status, ""
    url = task["content"]["url"]
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username is not None:
        raise ValueError
    return status, url


async def _send_video(matcher: type[Matcher], url: str) -> None:
    try:
        await matcher.send(MessageSegment.video(url))
    except ActionFailed:
        await matcher.send(MessageSegment.text(f"视频已生成，下载链接\n{url}"))


async def _wait_for_video(client: httpx.AsyncClient, task_id: str) -> tuple[str, str]:
    while True:
        await asyncio.sleep(_POLL_SECONDS)
        status, url = await _video_status(client, task_id)
        if url or status in {"failed", "cancelled", "expired"}:
            return status, url


async def _check_access(matcher: type[Matcher], event: MessageEvent) -> None:
    if not isinstance(event, PrivateMessageEvent):
        await matcher.finish("请私聊使用 MiniMax 生成指令。")
    allowed = config.minimax_media_allowed_users | get_driver().config.superusers
    if event.get_user_id() not in allowed:
        await matcher.finish("这个 QQ 号还没有开通生图和视频权限。")
    if not config.minimax_api_key.get_secret_value():
        await matcher.finish("请在 .env 填写 MINIMAX_API_KEY 后重启机器人。")


@asynccontextmanager
async def _generation(
    matcher: type[Matcher],
    bot: Bot,
    event: MessageEvent,
    prompt: str,
    usage: str,
) -> AsyncIterator[httpx.AsyncClient]:
    """统一授权与会话占用，让同一个账号同时只发起一项生成任务。"""
    await _check_access(matcher, event)
    if not prompt:
        await matcher.finish(usage)
    key = (bot.self_id, event.user_id)
    if key in _ACTIVE:
        await matcher.finish("上一项生成任务还在处理。")
    _ACTIVE.add(key)
    try:
        async with httpx.AsyncClient(
            base_url=config.minimax_base_url,
            headers=config.minimax_headers(),
            timeout=30,
        ) as client:
            yield client
    finally:
        _ACTIVE.discard(key)


def _error_detail(exc: Exception) -> str:
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        logger.warning("MiniMax 媒体接口返回 HTTP {}", status)
        return {
            401: "请检查 MiniMax 密钥和账号所属站点。",
            402: "请检查 MiniMax 额度及当前套餐权限。",
            422: "MiniMax 无法处理这段描述。",
            429: "MiniMax 当前请求较多，稍后再试。",
        }.get(status, f"MiniMax 接口返回 HTTP {status}。")
    logger.warning("MiniMax 媒体任务未完成 ({})", type(exc).__name__)
    return "暂时拿不到生成结果。"


if config.minimax_enabled:
    image = on_command("生图", priority=8, block=True)
    video = on_command("视频", priority=8, block=True)
    video_status = on_command("视频状态", priority=8, block=True)

    @image.handle()
    async def generate_image(
        bot: Bot,
        event: MessageEvent,
        args: Message = CommandArg(),
    ) -> None:
        prompt = args.extract_plain_text().strip()
        async with _generation(
            image, bot, event, prompt, "用法 /生图 图片描述"
        ) as client:
            await image.send("正在生成图片。")
            try:
                await image.send(await _image(client, prompt))
            except (
                httpx.HTTPError,
                ActionFailed,
                KeyError,
                IndexError,
                TypeError,
                ValueError,
            ) as exc:
                await image.finish(_error_detail(exc))

    @video.handle()
    async def generate_video(
        bot: Bot,
        event: MessageEvent,
        args: Message = CommandArg(),
    ) -> None:
        prompt = args.extract_plain_text().strip()
        async with _generation(
            video, bot, event, prompt, "用法 /视频 视频描述"
        ) as client:
            task_id = ""
            try:
                task_id = await _create_video(client, prompt)
                await video.send(f"视频任务已提交，任务号 {task_id}。")
                status, url = await asyncio.wait_for(
                    _wait_for_video(client, task_id),
                    timeout=_VIDEO_WAIT_SECONDS,
                )
            except asyncio.TimeoutError:
                await video.finish(f"视频还在处理中。可用 /视频状态 {task_id} 查询。")
            except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
                hint = f"可用 /视频状态 {task_id} 查询。" if task_id else ""
                await video.finish(_error_detail(exc) + hint)
            if url:
                await _send_video(video, url)
            else:
                await video.finish(
                    MessageSegment.text(f"视频生成结束，状态 {status}。")
                )

    @video_status.handle()
    async def query_video(event: MessageEvent, args: Message = CommandArg()) -> None:
        await _check_access(video_status, event)
        task_id = args.extract_plain_text().strip()
        if not _is_task_id(task_id):
            await video_status.finish("用法 /视频状态 任务号")
        try:
            async with httpx.AsyncClient(
                base_url=config.minimax_base_url,
                headers=config.minimax_headers(),
            ) as client:
                status, url = await _video_status(client, task_id)
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
            await video_status.finish(_error_detail(exc))
        if url:
            await _send_video(video_status, url)
        else:
            await video_status.finish(MessageSegment.text(f"视频任务状态 {status}。"))
