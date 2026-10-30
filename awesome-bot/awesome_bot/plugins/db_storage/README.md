# db_storage 数据存储插件

MySQL 保存原始消息、会话与记忆正文，Chroma 保存可以重建的向量索引。
所有向量操作都要求 `ConversationScope`，其中包含 `self_id`、`message_type`、
`conversation_id`。范围由程序根据当前事件与 MySQL 会话生成，不允许模型指定任意范围。

## 文件分工

| 文件 | 职责 |
| --- | --- |
| config.py | 从 NoneBot 环境配置读取两种存储的参数 |
| schemas.py | 会话范围和检索结果结构 |
| api.py | 其他插件使用的统一接口，检索时回查 MySQL 有效记忆 |
| mysql/messages.py | 接收事件、发送成功回调，共用私聊／群聊保存逻辑，保存后索引文本 |
| mysql/queries.py | 按内部 ID 查原消息，或读取当前私聊／群聊的近期收发记录 |
| mysql/conversations.py | 私聊按机器人＋对方、群聊按机器人＋群号获取会话 ID |
| chroma/connection.py | 打开本地持久化集合，检查模型指纹 |
| chroma/embeddings.py | 本地 BGE CPU 向量化，不联网下载模型 |
| chroma/memories.py | 记忆索引的写入、更新、检索、删除 |
| chroma/messages.py | 原始聊天文本的向量写入和检索 |

## 消息保存流程

收到消息：`handle_message → save_message → save_private_message / save_group_message`。
发送成功：`handle_sent_message → save_message → save_private_message / save_group_message`。
两个保存函数共用 `_save_message` 的字段整理、SQL 和向量索引逻辑。

接收入口记录上报的私聊与群聊消息，不要求 @机器人。发送入口监听
`send_msg`、`send_private_msg`、`send_group_msg` 的成功响应，先用 `get_msg` 补充详情；
详情获取失败时仍保存已知发送信息。发送失败不记录为已发消息。
通过其他客户端手动发送的消息，只有 NapCat 上报自身消息时才能被接收入口保存；
合并转发等其他发送接口目前没有接入此回调。

私聊的 `peer_id` 是聊天对方，`user_id` 是实际发送者。群聊的 `group_id` 是群号，
`user_id` 是实际发送者。机器人回复的发送者是机器人自己的 QQ，方向为 `outgoing`。
消息段、发送者资料、时间及可取得的原始字段会保存；附件二进制文件不会自动下载。
同一会话内相同 OneBot `message_id` 重复上报时复用原记录，不重复插入。

MySQL 保存成功后，文本会调用 Chroma 索引；纯图片等无文本消息仅保存消息段。
向量失败单独记录日志，MySQL 原文仍保留。现有长文本超长保护仍然有效，
目前没有索引失败自动重试队列或历史记录自动补索引。

## Agent 上下文

`ai_agent/memory.py` 通过 `api.get_recent_messages` 读取近期记录，按时间整理给模型。
私聊隔离到聊天对方，群聊读取该群所有成员和机器人的消息，不按发问者拆分；
不同机器人、群和私聊之间隔离。用户消息带发送者名字及 QQ，机器人回复使用 `assistant`。
当前提问从历史中排除，再作为本轮消息追加。只有符合 Agent 响应规则的消息才触发回答。

默认取最近 30 条、历史文本最多 12000 字符，可在当前生效的 `.env` 中设置
`CHAT_HISTORY_LIMIT`（1～100）和 `CHAT_HISTORY_MAX_CHARS`（1000～100000）。
这些限制只影响发给模型的副本，不删除数据库记录，也不等于自动摘要。
同一会话的回答在当前进程内串行处理，发送并保存后再处理下一次回答。

## 配置

参考同目录 `storage.env.example`，将配置合并进当前生效的 `.env` / `.env.prod`。
Chroma 使用 `CHROMA_ENABLED` 控制启用，实际取值以当前生效的环境配置为准。

Chroma 数据保存在 `CHROMA_PATH`，使用独立集合 `CHROMA_COLLECTION`。
`EMBEDDING_MODEL_PATH` 指向已有的本地 BGE 模型目录，仅共享模型文件，不共享旧 RAG 数据。
更换模型权重、分词配置或查询前缀后需要换集合名并重新索引，禁止混用不同向量空间。
输入超过模型长度限制会报错，调用方应先分段或生成较短记忆，代码不会静默截断。
同步向量计算和 Chroma 调用均在线程执行；当前设计适用于一个 NoneBot 进程。

## 其他插件调用

```python
from nonebot import require

storage = require("db_storage")

# 会话 ID 必须由当前事件对应的 conversations 记录取得。
scope = storage.api.ConversationScope(
    self_id=str(event.self_id),
    conversation_id=conversation_id,
    message_type=event.message_type,
)

# 记忆必须先写入 MySQL memories 表，并关联 memory_sources。
await storage.api.index_memory(scope, memory_id)
hits = await storage.api.search_memories(scope, "之前聊过的兴趣爱好", top_k=5)
# [hit.model_dump() for hit in hits] 可作为 Agent 工具结果。

```

`index_memory` 从 MySQL 读取当前会话内仍然有效的记忆，再写入 Chroma；相同 ID 重试会更新。
`search_memories` 先过滤机器人、会话和类型，再回查 MySQL，排除失效或正文已变更的索引。
索引落后时返回结果可能少于 top_k；修改记忆后需要再次调用 index_memory。
`delete_memory_index` 只删除向量，不删除 MySQL 原文。业务删除应先把 MySQL 记忆标记失效，
再清理向量。两个数据库没有共同事务，索引失败需重试，不能认为 SQL 提交就等于索引成功。

## 当前边界

原始聊天文本已接入 Chroma 和 Agent 的 `search_memory` 工具；
目前不自动从聊天生成 `memories` 表里的摘要／提炼记忆。
直接在 MySQL 删除消息不会自动删除对应向量，但检索回查会过滤已不存在的消息。
数据库范围过滤只负责数据隔离，调用方仍必须验证当前用户有权访问该会话。
