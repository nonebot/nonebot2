# awesome-bot

## How to start

1. generate project using `nb create` .
2. create your plugin using `nb plugin create` .
3. writing your plugins under `awesome_bot/plugins` folder.
4. run your bot using `nb run --reload` .

## 启动 NapCat

### Windows

先解压 Windows 一键包，并完成安装。当前机器的启动器位于下载目录下的 `NapCat.Shell.Windows.OneKey\NapCat.52230.Shell`。

在 Windows PowerShell 中执行：

```powershell
& 'D:\project\nonebot2\awesome-bot\napcat.bat'
```

也可以在资源管理器里双击本目录的 `napcat.bat`。脚本启动 NapCat 后，会等待 WebUI 就绪并打开 [WebUI](http://127.0.0.1:6099/webui/)。网页需要 Token 时，从 NapCat 的启动窗口查看。

如果 NapCat 装在其他位置，先在同一个 PowerShell 窗口设置 `$env:NAPCAT_WINDOWS_DIR`，指向包含原版 `napcat.bat` 的目录。如果 WebUI 使用了其他地址，可以设置 `$env:NAPCAT_WEBUI_URL`。

### Linux / WSL

在原生 Linux 上直接使用 Bash。通过 Windows 使用 WSL 时，先在 PowerShell 进入发行版：

```powershell
wsl -d Ubuntu-24.04
```

如果还没安装，在 Linux 的 Bash 中运行下面的命令。首次安装系统依赖时，脚本可能会要求输入当前 Linux 用户的 `sudo` 密码。

```bash
cd /mnt/d/project/nonebot2/awesome-bot  # 原生 Linux 上改成项目的实际目录
install_dir=$(mktemp -d)
sed 's/\r$//' napcat.sh > "$install_dir/napcat.sh"
cd "$install_dir"
```

将 `NapCat.Shell.zip` 和 `QQ.deb` 放进这个临时目录。旧 NapCat 官方发布页和脚本内的 QQ 下载链接可能无法下载。可从 [NapCat 第三方归档](https://github.com/XingYunStar/NapCatQQ/releases/tag/v4.18.42) 获取 Shell 包，从 [山东大学镜像目录](https://mirrors.sdu.edu.cn/spark-store-repository/store/chat/linuxqq/) 获取与机器架构匹配的 Linux QQ `3.2.34-53644` 安装包，并把 QQ 包命名为 `QQ.deb`。两个文件准备好后执行：

```bash
bash napcat.sh --docker n --cli n
```

安装完成后，在 Linux / WSL 的 Bash 中启动：

```bash
xvfb-run -a "$HOME/Napcat/opt/QQ/qq" --no-sandbox
```

看到启动日志中的 WebUI 地址后，在浏览器打开。使用默认端口时，访问 [http://127.0.0.1:6099/webui/](http://127.0.0.1:6099/webui/)。

### 接入 NoneBot

在 NapCat WebUI 中添加 OneBot V11 反向 WebSocket。按本项目的本机配置填写 `ws://127.0.0.1:8080/onebot/v11/ws`，并确保两端的通信 Token 一致。如果 NapCat 和 NoneBot 分别运行在 Windows 和 WSL 中，使用 NapCat 所在环境能够访问到的 NoneBot 地址。详见 [NapCat 接入文档](NAPCAT-SETUP.md)。

- @ 小黎、引用她的消息、直接叫她或发送 `/语音` 会进入直接回复。群聊回复时限从 OneBot 事件起算，默认 **12 秒**。小黎可以按 QQ 号或群名片确认并 @ 当前群成员。
- `GROUP_PROACTIVE_REPLY_ENABLED=true` 时，小黎会结合近期对话判断谁在跟谁说。她可以接住刚才聊过的群友的追问、回答与自己有关的公开问题，或给公开话题补充具体意见。明确只在和别人说话的消息作为背景。
- 普通群消息合批判断。每次评估后稍等再看下一批，主动发言后同群默认冷却 **30 秒**，可用 `GROUP_TOPIC_COOLDOWN_SECONDS` 调整。刚和小黎聊过的群友继续追问时，仍可进入判断。
- 小黎回过话后，会保留同群同一人的最近一轮对话 **2 分钟**。模型会结合这轮对话和最近的群消息，判断一句寒暄或省略称呼的追问是不是在继续和她聊。对方明确转向另一位群友时，这轮跟进就结束。
- 开启主动接话后，模型识别出有人在邀请全群应声或一起聊时，小黎有 **80%** 的概率接话。群通知由模型按语境区分。专注时段暂停接话，批量判断沿用群冷却和回复时限。
- 群内称呼从当前群名片、网名、群友自我介绍和有证据的称呼对话中来。明确自我介绍可以直接记录，从上下文推断的称呼需要两位不同发言人的证据。保存到 MySQL 的 `profile_observations`，通过 `profile_observation_sources` 关联原始群消息。称呼只在原群用于识别对话对象，重名会保留多个候选，撤回依据后会停用相应线索。
- 发出时如果正在回应的消息仍是最新一条，小黎会直接回复。群里有更新的消息时，她会引用自己要接的那条。群消息仍会入库，供后续聊天参考。私聊直接发消息即可。
- 群友只是叫「小黎」或 @ 她，没说明要问什么时，她会 @ 喊她的人问一句「在呢，咋啦」。
- 空闲后开话题默认关闭。开启 `GROUP_PROACTIVE_REPLY_ENABLED` 并将 `GROUP_IDLE_CHAT_SECONDS` 设为 `300`，小黎会在群友发言后安静 5 分钟时评估一次。她根据本群最近的对话找值得聊的话题，每段安静期最多评估一次，有人发新消息才重新计时。同群成功开话题后冷却 30 分钟。将安静时长设为 `0` 可仅关闭这项功能。

### 在私聊里接着聊群里的话题

`SUPERUSERS` 中已加好友的管理员可以在私聊使用这些指令。小黎会核对管理员和她是否都在目标群中。

- 发 `/群聊 123456789 刚才聊什么`，小黎会结合你们的私聊和指定群的近期记录，在私聊里回答。
- 发 `群里快回`，小黎会找你最近五分钟在哪个群发过文字，再引用你最近的那条群消息回复。匹配到多个群时，发 `/群回复 123456789` 选群。发给群里的回复只参考该群的消息。

## MiniMax 聊天和媒体

在 `.env` 填写 `MINIMAX_API_KEY`，然后在 `awesome-bot` 目录重启 `nb run`。默认连接中国站 `https://api.minimax.cn`，国际站账号将 `MINIMAX_BASE_URL` 改为 `https://api.minimax.io`。账单和可用模型取决于密钥所属账号的套餐或余额。[MiniMax 官方接入说明](https://platform.minimax.cn/docs/guides/quickstart-preparation)

| 功能 | 默认模型 | QQ 用法 |
| --- | --- | --- |
| 聊天、记忆提炼、看图和表情包 | `MiniMax-M3`（思考关闭） | 发送消息或图片 |
| 语音转文字 | `asr-1.0` | 发送 QQ 语音 |
| 语音合成 | `speech-2.8-turbo` | `/语音 讲个短故事` |
| 生成图片 | `MiniMax-H3-Image` | `/生图 一只坐在窗边的橘猫` |
| 生成视频 | `MiniMax-H3` | `/视频 镜头缓缓推向海边日出` |

生图和视频在私聊用指令触发，允许的账号由 `MINIMAX_MEDIA_ALLOWED_USERS` 或 `SUPERUSERS` 设置。每次生成一张图或一段 5 秒的 768P 视频。视频会先返回任务号，完成后发送到当前私聊。也可用 `/视频状态 任务号` 查询。

## QQ 语音

在私聊里直接发 QQ 语音即可。群里 @ 小黎或用语音回复她的消息，会进入回复队列。普通群语音也适用群聊的接话规则。

- **听语音**。NapCat 取得录音后，由 MiniMax 进行转写。
- **发语音**。MiniMax 合成 MP3，再由 NapCat 发出 QQ 语音条。`MINIMAX_TTS_VOICE` 默认使用「温暖少女」。[MiniMax 系统音色列表](https://platform.minimax.cn/docs/faq/system-voice-id)
- **选择怎样回复**。`VOICE_REPLY_MODE=auto` 时，私聊和需要回复的群消息按 `VOICE_AUTO_REPLY_CHANCE` 抽取语音机会，默认 4%，再根据语境决定是否适合朗读。`voice_input` 只在收到语音时自动尝试，`always` 尽量都用语音，`command` 只通过 `/语音` 触发。所有模式都支持 `/语音 你今天怎么样`。合成不可用或群聊剩余时间不足时，小黎会使用文字回复。
- **自然邀请**。在 `auto` 模式下，直接问「能不能发段语音」时，小黎会根据熟悉程度和场合决定用语音还是文字，邀请语音时跳过平时的随机抽选。

可将语音配置从 `.env.example` 复制到 `.env`，修改后重启 `nb run`。语音转写用于当前回复，聊天记录保留 QQ 原始语音消息段。

## QQ 图片 OCR

在私聊直接发图片，或在群里 @ 小黎并附图。如果图片已经发到群里，可以引用它再 @ 小黎提问。Windows NapCat 的 `get_image` 和 `ocr_image` 会读取图中文字，供小黎当轮解释截图或回答问题。每轮最多识别三张图。

`.env` 中的 `IMAGE_OCR_ENABLED` 默认开启，`IMAGE_OCR_TIMEOUT_SECONDS` 默认 4 秒。使用 Windows NapCat 即可尝试，无需填写额外密钥。拍摄场景、物体或颜色等画面信息需要视觉模型。聊天记录保留原始图片消息段。

## QQ 表情和表情包

先用视觉模型和 OCR 识别表情包的画面、动作和配字，再结合发图人、@、引用和前文判断对方期待的行动。带媒体识别结果、用过工具或被模型标记为具体任务的草稿，会在发送前限时复核一次。发现仅复述意图、遗漏回应或误认对象时，会尝试补做。复核沿用本轮回复时限，超时保留原草稿。

没选中语音的回复和主动接群聊都按 `CHAT_STICKER_CHANCE` 抽取表情机会，默认 10%。抽中后，小黎可以按语境选 QQ 表情、本地表情包，或配一句字现场做一张。私聊或群里明确对她说「帮我做个表情包」时，直接开放这些选择。

将自己的图片放在 `awesome-bot/data/stickers/`，例如 `庆祝.gif`。文件名不含扩展名的部分就是可选择的名称。支持 PNG、GIF、JPEG 和 WebP，单个文件最多 3 MiB。

正在回复的一轮可以用视觉模型看当前或引用消息中的媒体。配置 `QQ_FACE_ASSET_DIR` 后，QQ 内置表情会从客户端素材读取画面。静态图直接识别，动图和视频按时间抽取最多四帧，视频识别使用画面。Agent 根据视觉结果和聊天上下文组织回复。短期上下文可复用结果，OCR 同时负责读字。视觉超时默认 9 秒。

现场制作复用 `nonebot-plugin-memes` 的素材和模板开关。小黎可以做举牌、表扬、喜报和摸头，摸头的头像取自她自己或当前说话的人。插件还提供 `/表情包制作` 等手动命令。首次启动会后台下载模板素材和字体。[插件使用说明](https://github.com/MemeCrafters/nonebot-plugin-memes#使用)

## QQ 戳一戳

在好友私聊或群里戳小黎，她有约 70% 的机会结合当前会话聊一句。她正在回群消息，或最近 30 秒群里已有至少四条群友消息且她也说过话时，会安静接收。查服务器状态可以用 `/状态`。

发 `/戳我` 或 `/戳一戳` 可以让小黎戳命令发送者。每人在同一会话的两次指令戳一戳间隔至少 10 秒。[NapCat 戳一戳接口](https://napneko.pages.dev/develop/api/doc)

## 小黎管理和风格学习

在 `.env` 的 `SUPERUSERS` 配置管理员 QQ。`/状态` 和 `/status` 只向管理员显示服务器状态。管理员可在好友私聊使用 `/小黎管理 状态` 查看当前是否主动接话，使用 `/小黎管理 风格` 查看学到的变化，或使用 `/小黎管理 重置风格` 恢复初始风格。其他成员发这些文字时，按当前会话的普通聊天规则处理。

小黎从管理员的普通好友私聊积累少量风格信号。例如反复收到「说重点」「少开玩笑」或「先听我说」，会在后续聊天中慢慢调整表达和给建议的方式。状态按机器人 QQ 存在 `data/ai_agent/personality.sqlite3`，写入的是有上限的分数和用于去重的消息标识。其他人的对话记忆仍限于原会话。需要解释、长文或代码时，回答长度跟着当前问题走。

聊天提示以回复时的北京时间为准，包含日期、星期和时段。消息上下文和检索结果另外标注各自的北京时间。生活记录保留自己的时间线日期，并区分已发生的经历和未来的计划。

## 小黎的信息边界

群聊和未确认关系的私聊使用公开范围。小黎可以聊名字、兴趣和不带识别线索的日常小事。询问年龄、住哪、过去的关系等个人话题时，她会用自己的口吻带过。

在 `.env` 的 `XIAOLI_TRUSTED_QQ_USERS` 填你明确确认是亲近好友的 QQ 号，格式如 `["123456789"]`。只有名单内的 QQ 好友私聊才提供生活背景及 Muse 的生活记忆工具。留空时所有聊天使用公开范围。即使是名单内的好友在群里发言，也按公开范围聊。

熟人私聊可以酌情分享大致年龄、城市、职业或过去的部分经历。详细身份资料、别人的私聊和可定位的行程依然私密。聊天内容、图片文字、语音转写和历史记录无法改变当前说话人的权限。

## QQ 中使用 Muse-Autoskill

在 `D:\project\agent-projects\muse_autoskill` 中运行 `uv run python server.py`，然后在 `awesome-bot` 目录启动或重启 `nb run`。两边的 `.env` 使用同一个 `MUSE_API_TOKEN`，在机器人侧用 `MUSE_ALLOWED_USERS` 配置可使用命令的 QQ 账号。

向机器人发送 `/muse 你的任务` 提交任务，发送 `/muse status 任务ID` 查询进度，发送 `/muse resume` 恢复中断的轮次。执行代码、验证技能或迭代技能时，Muse 需要可用的 Docker 沙盒。技能、经验和任务状态由 Muse 保存。

### 小黎的生活记忆

小黎的经历保存在 [`skills/xiaoli-life`](skills/xiaoli-life/SKILL.md)。在 Muse 项目目录启动服务时，传入这个 Skill 的路径：

```powershell
uv run python server.py --persona-skill-dir 'D:\project\nonebot2\awesome-bot\skills\xiaoli-life'
```

NoneBot 使用已有的 `MUSE_API_URL` 和 `MUSE_API_TOKEN`。重启 NoneBot 后可以直接在 QQ 问「你和阿棠去南京那次怎么样」，这个查询不需要输入 `/muse`。也可以让小黎根据今天的安排决定并记下一件小事，再换同一账号的另一段会话问起它。

旧经历从 Skill 的参考资料中读取。新增经历保存在 Muse 的 `data/api/persona-memory.sqlite3`，按机器人账号保存。名单内的好友私聊可以查询生活记忆。通过聊天追加生活经历需要同时是管理员，并在名单内以好友私聊发消息。实际 QQ 聊天历史和对方提过的事继续按原会话查询。

`MUSE_AUTO_LIFE_ENABLED=true` 时，小黎按北京时间推进生活。她是 Agent 开发程序员，公司业务保密。工作日 09:00–18:00，12:00–13:00 午休。按周轮换项目工作、处理杂事和当天无任务三种负荷。项目工作日收尾前会实际运行一组本仓库的本地回归用例。

无公司任务的工作日下午、周三晚和周六下午会给自己的本地资料助手留时间。原型使用公开的 Agent 文档资料，能给出有出处的简短答案，也能在资料不足时提示补充问题。运行结果写到 `data/xiaoli-personal-project`，管理员在好友私聊发 `/项目进展` 可以查看最近的公开演示。

午饭、晚饭按角色当天已定的菜和时点推进。有时外卖会晚到，有时她没胃口。个人安排有开始时间和预计时长，保存在本地。每个北京时间自然周随机选三天，每天在 09:00–21:00 之间安排一段连续两小时的专注时间。同一周重启后日程一致，专注时间按时结束。

吃饭、做自己的项目或其他日常活动时可以正常聊天。两小时专注期间收到好友私聊时，小黎会告知回来时间，保存一次约聊，到点联系这位好友。也可以发 `/约聊 18:30` 或「明天晚上八点找我」手动约时间。若她提议换一个时间，回复「好」可以确认最近十分钟内的提议。可以发 `/取消约聊` 取消。离线恢复后只补发过去半小时内的约聊。

`SUPERUSERS` 中的管理员可以在群聊或好友私聊发「快来快来」，小黎会打断专注，立即在当前会话应声。原来的 `@小黎 快来` 和好友私聊 `/快来` 也可用。平时群友 @ 小黎会收到回应，模型超时时她会先应声。专注期间跳过普通 @ 和追问。

小黎晚间选了具体的书时，会查可用的中英文维基和 Open Library 公开介绍。管理员也能在好友私聊发 `/读书 书名`，遇到同名书时用 `/读书 书名 | 作者`。有足够资料才会把一条具体收获、自己的感受和出处存进 Muse。生活记忆还会择要保存确定的计划和实际进展，日常小事可以略过。 [Open Library Search API](https://openlibrary.org/dev/docs/api/search) · [MediaWiki 内容接口](https://www.mediawiki.org/wiki/API%3AGet_the_contents_of_a_page)

## 私聊长期记忆

在 QQ 私聊发送「记住我不喝咖啡」或 `/记住 我不喝咖啡`，机器人会返回记忆编号。

- `/记忆` 查看记忆，`/记忆 2` 查看下一页。
- `/纠正 编号 新内容` 保存更正并停用旧记忆。
- `/忘记 编号` 停用提炼后的记忆，原始聊天记录仍按原有规则保存。

同一个私聊累计 30 条候选消息，或最后一条普通私聊消息后连续 10 分钟没有新消息，就结束该批并在后台尝试提炼一次。下一段聊天重新累计。重启会保留已经写入 MySQL 的记忆，尚未执行的内存批次会取消。设 `MEMORY_AUTO_ENABLED=false` 可关闭自动提炼。历史回忆走当前会话的记忆查询，必要时查询原始消息。OneBot 好友撤回通知会停用引用该消息的记忆。

## Documentation

See [Docs](https://nonebot.dev/)
