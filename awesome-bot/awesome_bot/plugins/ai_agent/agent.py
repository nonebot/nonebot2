import asyncio
import json
from weakref import WeakValueDictionary

from nonebot import get_plugin_config, logger, on_message
from nonebot.adapters.onebot.v11 import GroupMessageEvent, MessageEvent
from nonebot.compat import model_dump
from nonebot.rule import to_me
from openai import AsyncOpenAI
from openai.types.chat import ChatCompletionMessageParam
from typing import cast

from .config import Config
from .memory import format_user_message, load_history
from .prompts import SYSTEM_PROMPT
from .tools import TOOLS, search_chat_messages

config = get_plugin_config(Config)
client = AsyncOpenAI(api_key=config.chat_api_key, base_url=config.chat_base_url)
# 同一群／私聊串行回答，成功发送及保存后，下个问题才能继续读取历史。
_conversation_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
chat = on_message(rule=to_me(), priority=99, block=True)


@chat.handle()
async def handle_chat(event: MessageEvent):
    if str(event.user_id) == str(event.self_id):
        return  # 自身消息可以记录，但不要触发机器人回复自己。
    group = isinstance(event, GroupMessageEvent)
    target_id = event.group_id if group else event.user_id
    key = f"{event.self_id}:{event.message_type}:{target_id}"
    lock = _conversation_locks.setdefault(key, asyncio.Lock())
    async with lock:
        try:
            history = await load_history(
                event, config.chat_history_limit, config.chat_history_max_chars,
            )
            user_text = format_user_message(
                str(event.user_id), model_dump(event.sender), event.get_plaintext(),
                event.time,
                model_dump(event.anonymous) if group and event.anonymous else None,
            )
            messages: list[ChatCompletionMessageParam] = [
                {"role": "system", "content": SYSTEM_PROMPT},
                *history,
                {"role": "user", "content": user_text},
            ]
            response = await client.chat.completions.create(
                model=config.chat_model, messages=messages, tools=TOOLS, tool_choice="auto",
            )
            reply = response.choices[0].message
            if reply.tool_calls:
                messages.append(cast(ChatCompletionMessageParam, reply.model_dump(exclude_none=True)))
                for call in reply.tool_calls:
                    if call.type != "function" or call.function.name != "search_memory":
                        raise ValueError("模型请求了未知工具")
                    arguments = json.loads(call.function.arguments)
                    if not isinstance(arguments, dict):
                        raise ValueError("工具参数格式错误")
                    query = arguments.get("query")
                    if not isinstance(query, str) or not query.strip():
                        raise ValueError("查询词必须是非空字符串")
                    logger.info(f"模型请求调用工具：{call.function.name}")
                    result = await search_chat_messages(query=query, event=event)
                    logger.info(f"聊天记录检索返回 {len(json.loads(result)['messages'])} 条")
                    messages.append({"role": "tool", "tool_call_id": call.id, "content": result})
                response = await client.chat.completions.create(
                    model=config.chat_model, messages=messages, tools=TOOLS, tool_choice="none",
                )
                reply = response.choices[0].message
            text = reply.content
            if not text or not text.strip():
                raise ValueError("模型没有返回文字。")
        except Exception:
            logger.exception("聊天或记忆检索失败")
            text = "聊天暂时出了点问题，等会儿再试试。"

        # send 成功后 db_storage 的 API 回调会保存回复，不重复手动入库。
        # 发送异常不混入模型异常处理，避免再发送一条造成重复。
        await chat.send(text)
    await chat.finish()
