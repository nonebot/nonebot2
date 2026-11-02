import random
from nonebot import on_command
from nonebot.params import CommandArg
from nonebot.adapters.onebot.v11 import Message

roll = on_command(
    "roll",
    )


@roll.handle()
async def handle_roll(args: Message = CommandArg()):
    text = args.extract_plain_text().strip()
    count,side=text.split("d")
    count = int(count)
    side = int(side)
    result = []
    steps = []
    for _ in range(count):
        result.append(random.randint(1, side))
        t = "+".join(str(n) for n in result)
        steps.append(f"{t}={sum(result)}")

    await roll.finish("\n".join(steps))


