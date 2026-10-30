# 本机 QQ / NapCat / NoneBot 配置

2026-10-27 配置：QQ 3.2.34-53644、LiteLoaderQQNT 1.4.1、NapCat Framework 4.18.41、NoneBot2 2.5.0、OneBot 适配器 2.4.6。

## 日常启动

从应用菜单启动 QQ，登录账号。插件随桌面 QQ 加载。

NoneBot 如果已运行，不要重复启动。未运行时，在 fish 终端执行：

```fish
cd /home/zjq/project/nonebot2/awesome-bot
source .venv/bin/activate.fish
nb run
```

WebUI：<http://127.0.0.1:6099/webui/>。
WebUI 登录 Token 位于 `/home/zjq/LiteLoaderQQNT/plugins/napcat/config/webui.json`，请在本机查看，不要公开。

NapCat 使用反向 WebSocket 连接 `ws://127.0.0.1:8080/onebot/v11/ws`。
通信 Token 已写入本目录 `.env.dev` 和 NapCat 对应账号的 OneBot 配置；与 WebUI 登录 Token 不同。

用另一个 QQ 账号私聊机器人发送 `/echo 测试`，应收到 `测试`；群聊需先 @机器人。
本次未代用户发送消息。

## 已验证

- QQ 图形窗口已恢复（用户确认）。
- WebUI 页面 HTTP 200，登录鉴权成功。
- QQ 登录状态 `ready`，`coreReady=true`。
- OneBot `get_status` 返回 `online=true`、`good=true`。
- NoneBot 成功启动，日志确认 OneBot V11 连接成功。

## 本机兼容修复

- LiteLoader `src/main/store.js` 改用插件目录拼接路径，避免 Node.js 新版本中 `dirent.path` 不存在导致 QQ 启动失败。
- NapCat 的 `manifest.json` 是本地补充的加载清单，发布 ZIP 原本缺少该文件。
- NapCat `napcat.cjs` 兼容新版 QQ：保留新版原生接口，通过 LiteLoader 登录完成事件取得 `getNTWrapperSession("nt_1")`，再完成协议端初始化。
- NoneBot 配置了 `FILEHOST_HOST_OVERRIDE=http://127.0.0.1:8080`，避免文件托管插件解析请求头时的 Pydantic 兼容错误。

备份：

- `/opt/QQ/resources/app/package.json.before-liteloader`
- `/home/zjq/LiteLoaderQQNT/src/main/store.js.before-node24-fix`
- `/home/zjq/LiteLoaderQQNT/plugins/napcat/napcat.cjs.before-qq53644-fix`
- NapCat OneBot 配置旁的 `.json.before-nonebot`
- 本目录 `pyproject.toml.before-napcat` 和 `.env.dev.before-napcat`

这些是本机补丁，更新 QQ、LiteLoader 或 NapCat 后需要重新核对兼容性。
修复过程启动的进程日志位于 `/tmp/qq-napcat-repair.log` 和 `/tmp/nonebot-napcat-repair.log`，可能含密钥或账号信息，不要原样公开。
QQ 仍输出窗口尺寸处理相关的 `TypeError`；当前图形窗口可用，协议接口和连接验证通过，此日志未通过修改 QQ 内部代码处理。
