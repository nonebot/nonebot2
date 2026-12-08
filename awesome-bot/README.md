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

- 默认只回复明确说给小黎的群消息，例如 @ 她、引用她的消息或发送 `/语音`。群聊回复时限从 OneBot 事件时间起算，默认 **12 秒**。小黎可以按 QQ 号或群名片在当前群中确认并 @ 成员。
- 如需重新开启普通群聊接话，可将 `GROUP_PROACTIVE_REPLY_ENABLED` 改为 `true`。开启后小黎会短暂合并最近几条群消息，再决定是否接话。主动接话发出后同群默认冷却 **30 秒**，可用 `GROUP_TOPIC_COOLDOWN_SECONDS` 调整。
- 发出时如果正在回应的消息仍是最新一条，小黎会直接回复。群里有更新的消息时，她会引用自己要接的那条。群消息仍会入库，供后续聊天参考。私聊直接发消息即可。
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

没选中语音的回复按 `CHAT_STICKER_CHANCE` 抽取表情机会，默认 10%。抽中后，小黎根据上下文选择合适的 QQ 内置表情或本地表情包，可以配一句文字，也可以单独发送。

将自己的图片放在 `awesome-bot/data/stickers/`，例如 `庆祝.gif`。文件名不含扩展名的部分就是可选择的名称。支持 PNG、GIF、JPEG 和 WebP，单个文件最多 3 MiB。

收到表情时，机器人先读取 QQ 表情 ID 和 NapCat 提供的表情包名称。正在回复的一轮可以用 MiniMax 理解一张未知图片，GIF 读取首帧。识别超时或暂不可用时使用已有标签。

制作表情包由独立的 `nonebot-plugin-memes` 处理。发 `/表情包制作` 看模板，发 `/表情搜索 摸` 查关键词，发 `/摸 自己` 用自己的 QQ 头像制作摸头 GIF。模板命令前缀在 `.env` 的 `MEMES_COMMAND_PREFIXES` 中配置。首次启动会后台下载模板素材和字体。[插件使用说明](https://github.com/MemeCrafters/nonebot-plugin-memes#使用)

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

将 `MUSE_AUTO_LIFE_ENABLED` 改为 `true` 后，只要 NoneBot、Muse 和 QQ 连接在运行，小黎就会按北京时间推进角色生活。工作日 09:00–18:00 按固定业务排班，12:00–13:00 午休，17:30 开始整理交接，周六日按休息日。角色岗位的时段与业务参考 TAKAI 中国公开资料。 [零售 ERP 业务](https://www.takai-china.com/zh/erp-retail.html) · [公开工作时段](https://www.takai-china.com/zh/index.html)

工作日从 09:00、13:00、17:30、20:00 开始检查对应阶段，周末只有早晚两段。每段最多保存一条。生活记忆 Skill 只留下确定的计划、值得回想的经历或会影响下一步的进展。碰到例行小事和记不清的内容可以跳过，重启后也会记得这个阶段已经检查过。

## 私聊长期记忆

在 QQ 私聊发送「记住我不喝咖啡」或 `/记住 我不喝咖啡`，机器人会返回记忆编号。

- `/记忆` 查看记忆，`/记忆 2` 查看下一页。
- `/纠正 编号 新内容` 保存更正并停用旧记忆。
- `/忘记 编号` 停用提炼后的记忆，原始聊天记录仍按原有规则保存。

同一个私聊累计 30 条候选消息，或最后一条普通私聊消息后连续 10 分钟没有新消息，就结束该批并在后台尝试提炼一次。下一段聊天重新累计。重启会保留已经写入 MySQL 的记忆，尚未执行的内存批次会取消。设 `MEMORY_AUTO_ENABLED=false` 可关闭自动提炼。历史回忆走当前会话的记忆查询，必要时查询原始消息。OneBot 好友撤回通知会停用引用该消息的记忆。

## Documentation

See [Docs](https://nonebot.dev/)
