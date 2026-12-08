"""复制到 NoneBot2 的 plugins/，适用于 OneBot v11 / NapCat。"""

import asyncio
import hashlib
from time import monotonic

import httpx
from nonebot import get_driver, get_plugin_config, on_command
from nonebot.adapters.onebot.v11 import Bot, Message, MessageEvent, MessageSegment
from nonebot.params import CommandArg
from pydantic import BaseModel, Field


class Config(BaseModel):
    muse_api_url: str = "http://127.0.0.1:8000"
    muse_api_token: str = ""
    muse_allowed_users: set[str] = Field(default_factory=set)
    muse_poll_seconds: int = Field(default=120, ge=1, le=1800)


config = get_plugin_config(Config)
muse = on_command("muse", priority=10, block=True)


async def reply(text: str):
    # 只发送文本，绝不能让模型返回的 [CQ:...] 被解释成 QQ 操作。
    if len(text) > 12000:
        text = text[:12000] + "\n（答复较长，完整内容可通过 Muse API 查询。）"
    for offset in range(0, len(text), 1500):
        await muse.send(MessageSegment.text(text[offset : offset + 1500]))


@muse.handle()
async def handle(bot: Bot, event: MessageEvent, args: Message = CommandArg()):
    allowed = config.muse_allowed_users | set(get_driver().config.superusers)
    if str(event.user_id) not in allowed:
        await muse.finish("当前账号未获准使用 Muse，请配置 MUSE_ALLOWED_USERS。")
    if not config.muse_api_token:
        await muse.finish("尚未配置 MUSE_API_TOKEN。")
    text = args.extract_plain_text().strip()
    if not text:
        await muse.finish(
            "用法：/muse 你的问题；/muse new 新话题；/muse resume；/muse status 任务ID"
        )
    # 群、私聊和不同发言人分别使用 Muse 会话，任务查询也受这层范围约束。
    scope = f"onebot11:{bot.self_id}:{getattr(event, 'group_id', 'private')}:{event.user_id}"
    conversation = hashlib.sha256(scope.encode()).hexdigest()
    request_id = f"qq:{event.time}:{event.message_id}"
    headers = {"Authorization": f"Bearer {config.muse_api_token}"}
    try:
        async with httpx.AsyncClient(
            base_url=config.muse_api_url.rstrip("/"),
            headers=headers,
            timeout=15,
        ) as client:
            if text.startswith("status "):
                job_id = text.split(maxsplit=1)[1].strip()
                if len(job_id) != 64 or any(
                    c not in "0123456789abcdef" for c in job_id
                ):
                    await muse.finish("任务 ID 格式不正确。")
                response = await client.get(
                    f"/v1/jobs/{job_id}", params={"conversation_id": conversation}
                )
            else:
                payload = {"conversation_id": conversation, "request_id": request_id}
                if text == "resume":
                    endpoint = "/v1/resume"
                else:
                    endpoint = "/v1/messages"
                    new_session = text.startswith("new ")
                    message = text[4:].strip() if new_session else text
                    if not message:
                        await muse.finish("请在 new 后填写新话题。")
                    payload.update(message=message, new_session=new_session)
                response = await client.post(endpoint, json=payload)
            response.raise_for_status()
            job = response.json()
            if job["state"] in {"queued", "running"}:
                await reply(f"已接收，正在处理。任务 ID：{job['job_id']}")
            # 本地轮询结束后，后台任务仍可继续，之后可按任务 ID 查询。
            deadline = monotonic() + config.muse_poll_seconds
            while job["state"] in {"queued", "running"} and monotonic() < deadline:
                await asyncio.sleep(2)
                response = await client.get(
                    f"/v1/jobs/{job['job_id']}",
                    params={"conversation_id": conversation},
                )
                response.raise_for_status()
                job = response.json()
            if job["state"] == "finished":
                answer = job["answer"] or "本轮没有返回文字。"
                if job["task_status"] not in {"completed", "waiting_input", "blocked"}:
                    answer = f"本轮状态：{job['task_status']}\n{answer}"
                await reply(answer)
            elif job["state"] in {"failed", "interrupted"}:
                await reply(job.get("error") or "执行中断，可尝试 /muse resume。")
            else:
                await reply(f"仍在处理，可稍后发送：/muse status {job['job_id']}")
    except httpx.HTTPStatusError as error:
        try:
            detail = error.response.json().get("detail", "接口请求失败")
        except ValueError:
            detail = "接口请求失败"
        await reply(f"Muse 返回 {error.response.status_code}：{detail}")
    except httpx.RequestError:
        await reply(
            "无法连接 Muse 服务，请检查地址和服务状态；若任务已接收，请用任务 ID 查询，避免重复提交。"
        )
