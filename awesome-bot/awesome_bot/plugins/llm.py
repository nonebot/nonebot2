from openai import AsyncOpenAI
from nonebot import on_command
from nonebot.adapters.onebot.v11 import Message
from nonebot.params import CommandArg



client=AsyncOpenAI(
    api_key="sk-Di98ZiRCBQdl41QhBmZiFcFaxV65qf4hU53TB9Ugd0eUtq3v",
    base_url="http://183.147.142.111:30000/v1",
)

chat=on_command(
    "聊天"
)

@chat.handle()
async def handle_chat(args: Message=CommandArg()):
    text=args.extract_plain_text().strip()
    response=await client.chat.completions.create(
        model="gpt-3.5-turbo",
        messages=[
        {
            "role":"system",
            "content":"你是一个有帮助的助手。"
        },
        {
            "role":"user",
            "content":text
        }
    ],
        temperature=0.7,
        max_tokens=2000,
    )
    await chat.finish(response.choices[0].message.content)