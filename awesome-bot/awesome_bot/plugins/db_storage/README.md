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
| redis/connection.py | Redis 连接池、启动检查和关闭清理 |
| redis/messages.py | 近期聊天缓存、SQL 回填和保存后的增量更新 |
| chroma/connection.py | 打开本地持久化集合，检查模型指纹 |
| chroma/embeddings.py | 本地 BGE CPU 向量化，不联网下载模型 |
| chroma/memories.py | 记忆索引的写入、更新、检索、删除 |
| chroma/messages.py | 原始聊天文本的向量写入和检索 |
| chroma/reranking.py | 本地 Cross-Encoder 对召回的聊天记录进行相关性重排 |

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

MySQL 保存成功后先更新 Redis 近期缓存，再为文本调用 Chroma 索引；
纯图片等无文本消息保留消息段，也会进入近期缓存，但不生成文本向量。
向量失败单独记录日志，MySQL 原文仍保留。现有长文本超长保护仍然有效，
目前没有索引失败自动重试队列或历史记录自动补索引。

## Agent 上下文

`ai_agent/memory.py` 通过 `api.get_recent_messages` 优先读取 Redis 近期记录，
缓存缺失时从 MySQL 回填，按时间整理给模型。
私聊隔离到聊天对方，群聊读取该群所有成员和机器人的消息，不按发问者拆分；
不同机器人、群和私聊之间隔离。用户消息带发送者名字及 QQ，机器人回复使用 `assistant`。
当前提问从历史中排除，再作为本轮消息追加。只有符合 Agent 响应规则的消息才触发回答。

默认取最近 30 条、历史文本最多 12000 字符，可在当前生效的 `.env` 中设置
`CHAT_HISTORY_LIMIT`（1～100）和 `CHAT_HISTORY_MAX_CHARS`（1000～100000）。
这些限制只影响发给模型的副本，不删除数据库记录，也不等于自动摘要。
同一会话的回答在当前进程内串行处理，发送并保存后再处理下一次回答。

## 配置

### Redis 临时状态

Redis 与 MySQL、Chroma 同级，连接代码放在 `redis/connection.py`。
配置项是 `REDIS_HOST`、`REDIS_PORT`、`REDIS_DB`，默认连接 `127.0.0.1:6379` 的 0 号库。
服务启用认证时再设置 `REDIS_USER`、`REDIS_PASSWORD`，无认证时省略。
密码可写成 `REDIS_PASSWORD='"your-password"'`，保留 JSON 字符串格式，
避免 NoneBot 将纯数字密码解析为整数。
机器人启动时通过 `PING` 检查连接，连接失败会抛出异常；关闭时释放连接池。
需要事先启动 Redis 服务。群聊等待状态、冷却或会话锁仍由原业务代码管理。

近期消息默认缓存每个会话最新 50 条，最近一次缓存更新后 43200 秒（12 小时）过期。
使用 `REDIS_RECENT_LIMIT`（1 到 100）和 `REDIS_RECENT_TTL`（正整数秒）调整。
缓存键格式是 `awesome_bot:recent:v1:{self_id}:{message_type}:{target_id}`，
`target_id` 在群聊中为群号，在私聊中为对方 QQ；不按群内发言者拆分。

收到的消息和机器人成功发送的消息统一更新缓存。已有缓存按 MySQL 内部 ID 替换记录，
以数据库实际保存值为准，并按消息时间、内部 ID 排序截取最近窗口。
缓存为空时先加载近期历史，不会只缓存新消息而遗漏旧上下文。
缓存保留当前消息，提供模型上下文时再排除当前提问，避免影响其他请求。
历史请求数量大于或等于缓存容量时直接查询 MySQL，不截短用户请求。

运行期间 Redis 读取或更新失败不会回滚已经保存的消息，历史读取回退到 MySQL。
缓存更新失败后，下次读取会强制从 MySQL 校准；进程首次访问每个会话也会校准一次。
该并发保证适用于单个 NoneBot 进程，多进程同时处理同一会话需另加跨进程协调。
直接修改或撤回 MySQL 中的旧消息不会立即更新已有缓存，需删除对应缓存键或等过期。

其他插件通过 `storage = require("db_storage")` 获取插件后，在异步函数中使用：

```python
key = f"awesome_bot:{event.self_id}:group:{event.group_id}:status"
await storage.redis_pool.set(key, "waiting", ex=60)
status = await storage.redis_pool.get(key)  # 字符串，或不存在时的 None。
await storage.redis_pool.delete(key)
```

临时数据应设置过期时间，键名应包含机器人及会话范围。MySQL 仍保存原始记录，
Chroma 仍负责向量检索。

### MySQL 与 Chroma

参考同目录 `storage.env.example`，将配置合并进当前生效的 `.env` / `.env.prod`。
Chroma 使用 `CHROMA_ENABLED` 控制启用，实际取值以当前生效的环境配置为准。

Chroma 数据保存在 `CHROMA_PATH`，使用独立集合 `CHROMA_COLLECTION`。
`EMBEDDING_MODEL_PATH` 指向已有的本地 BGE 模型目录，仅共享模型文件，不共享旧 RAG 数据。
更换模型权重、分词配置或查询前缀后需要换集合名并重新索引，禁止混用不同向量空间。
输入超过模型长度限制会报错，调用方应先分段或生成较短记忆，代码不会静默截断。
同步向量计算和 Chroma 调用均在线程执行；当前设计适用于一个 NoneBot 进程。

## 其他插件调用

### 聊天记录 RAG 重排

Agent 的 `search_memory` 工具实际调用 `api.search_chat_messages`。该接口先从 Chroma
召回最多 `RAG_RECALL_LIMIT` 条消息（默认 40），限定机器人、会话、消息类型和
`record_type=message`，再回查 MySQL，过滤已删除、已标记撤回、索引正文过期及重复 ID。
有效候选经过本地 `bge-reranker-base` 重排，最终最多返回 `RAG_TOP_K` 条（默认 10）。
候选不足时返回实际有效数量，不凑足条数。调用方显式传入 `top_k` 时覆盖默认返回数量。

```dotenv
RAG_TOP_K=10
RAG_RECALL_LIMIT=40
RAG_RERANK_ENABLED=true
RAG_RERANK_MODEL_PATH=/home/zjq/project/rag/models/bge-reranker-base
RAG_RERANK_BATCH_SIZE=4
```

向量模型负责召回，重排模型读取“查询＋消息正文”并给出新的相关性分数。
只复用本地模型文件，不下载模型、不重建或修改 Chroma 向量。CPU 推理放在线程中执行，
模型首次使用时加载，后续复用。首次检索会有模型加载开销。
`vector_distance` 越小越相似；`rerank_score` 越大越相关，属于原始 logits，不是概率。
`retrieval_rank` 保留原始召回排名。重排输入最多 512 tokens，长消息只截取用于打分的副本，
返回正文保持完整，并用 `rerank_truncated` 标记。查询本身过长时不截断查询。
重排失败会记录日志并退回向量召回顺序；设置 `RAG_RERANK_ENABLED=false` 可关闭精排。
Redis 近期聊天缓存仍独立运行，不参与这条 RAG 排序链路。

开启 `LOG_LEVEL=DEBUG` 后，可按 `[RAG:检索编号]` 查看同一次请求的查询与会话范围、
Chroma 召回的向量 ID 和距离、MySQL 校验的过滤原因，以及最终返回顺序和分数。
最终明细包含发送者、时间及前 80 个字符的正文预览；INFO 级别保留数量汇总。
每条工具结果还包含 `trace_id`、`vector_id`、`self_id`、`message_type`、
`conversation_id`、`source_table`、`message_record_id` 和 `message_id`。
其中 `message_record_id` 是来源表内部 ID，`message_id` 是 QQ／OneBot 消息 ID。
查原文时使用来源表、机器人、会话和内部 ID 一起定位，避免混淆群聊与私聊表的同号记录。

### 提炼记忆接口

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
