"""通过 NapCat 自带接口发纯文字说说，仅允许 SUPERUSERS 私聊使用。"""

from nonebot import on_command
from nonebot.adapters.onebot.v11 import Bot, Message, MessageEvent, PrivateMessageEvent
from nonebot.exception import ActionFailed, ApiNotAvailable, NetworkError
from nonebot.params import Command, CommandArg
from nonebot.permission import SUPERUSER


async def private_only(event: MessageEvent) -> bool:
    return isinstance(event, PrivateMessageEvent)


publish = on_command(
    "发说说",
    aliases={"私密说说"},
    rule=private_only,
    permission=SUPERUSER,
    priority=10,
    block=True,
)


@publish.handle()
async def handle_publish(
    bot: Bot,
    args: Message = CommandArg(),
    command: tuple[str, ...] = Command(),
) -> None:
    content = args.extract_plain_text().strip()
    if not content:
        await publish.finish(
            "用法：/发说说 内容（好友可见）\n"
            "或 /私密说说 内容（仅自己可见）。发送命令会直接发布。"
        )
    if any(segment.type != "text" for segment in args):
        await publish.finish("这个版本只支持纯文字，请不要附带图片或其他消息。")

    private = command == ("私密说说",)
    try:
        result = await bot.call_api(
            "send_qzone_msg",
            content=content,
            images=[],
            ugc_right=64 if private else 4,
            target_uins=[],
        )
    except ApiNotAvailable:
        await publish.finish("接口不可用，请检查 NapCat 与 NoneBot 的连接。")
    except ActionFailed:
        await publish.finish(
            "NapCat 返回发布错误，请查看 NapCat 日志，并检查 QQ 空间是否已发布。"
        )
    except NetworkError:
        await publish.finish(
            "连接异常，无法确认发布结果。请先查看 QQ 空间，避免重复发布。"
        )
    else:
        if not isinstance(result, dict) or not result.get("tid"):
            await publish.finish("未收到说说 ID，请先查看 QQ 空间确认结果。")
        visibility = "仅自己可见" if private else "好友可见"
        await publish.finish(f"说说已发布（{visibility}）。")
