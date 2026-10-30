# MySQL 表结构

本目录只保留一份完整建表 SQL：`001_initial.sql`。
已于 2026-10-29 14:21（北京时间）应用到本机 `qqbot`，共 12 张表。
SQL 用于空库初始化，不要在已经建表的数据库中重跑；插件启动不会自动执行它。
本轮更新前确认 12 张表全部为空，已备份并验证后更新数据库，没有丢弃聊天记录。

## 字段依据

- [OneBot 11 消息事件](https://github.com/botuniverse/onebot-11/blob/master/event/message.md)
- [OneBot 11 公开 API](https://github.com/botuniverse/onebot-11/blob/master/api/public.md)
- [OneBot 11 消息段数组](https://github.com/botuniverse/onebot-11/blob/master/message/array.md)
- [OneBot 11 消息段类型](https://github.com/botuniverse/onebot-11/blob/master/message/segment.md)

OneBot 定义协议字段，不定义数据库表。本项目使用其原字段名和原字段含义设计存储。
字段 COMMENT 均为中文，明确标记来源：

- `OneBot 标准字段`：消息、用户资料或群资料中已有的字段。
- `OneBot 标准标识复用`：使用标准 QQ 标识命名，在记忆、画像中保存关联用户或机器人。
- `NapCat 扩展`：生日、所在地、个性签名等实现扩展，不冒充 OneBot 11 标准资料。
- `存储扩展`：数据库内部 ID、会话关联、归档路径、摘要、记忆等协议没有定义的内容。

协议的数字 QQ 标识在数据库中以字符串保存；消息 ID 使用有符号 BIGINT，可保留负数。
这是存储类型选择，不改变协议字段名。`time` 是 Unix 秒级时间戳；应用生成的 DATETIME 使用 UTC。

## 本轮命名调整

| 位置 | 原字段 | 当前字段 |
| --- | --- | --- |
| conversations、user_profiles | bot_id | self_id |
| conversations | chat_type | message_type |
| conversations | target_id | 私聊 user_id、群聊 group_id，二选一 |
| conversations | display_name | 私聊 nickname、群聊 group_name |
| attachments | media_type | type，语音使用标准值 record |
| attachments | original_name、source_reference | file、url 分开保存，同时用 data 保留完整消息段参数 |
| memories | subject_user_id | user_id，表示该记忆涉及的用户 |

## 表的职责

| 表 | 内容 |
| --- | --- |
| users | user_id、nickname、sex、age，以及 QQ 资料扩展 |
| conversations | self_id、message_type、user_id/group_id 确定一个会话 |
| private_messages | 私聊消息事件字段和必要存储字段 |
| group_messages | 群消息事件字段和必要存储字段 |
| attachments | 媒体消息段 type、data、file、url，以及文件归档信息 |
| conversation_summaries | 会话摘要和已覆盖的消息边界 |
| memories | 从某个会话提取的长期记忆 |
| memory_sources | 记忆所依据的私聊或群消息 |
| profile_observations | 对某个用户在某个会话中的行为观察 |
| profile_observation_sources | 行为观察所依据的私聊或群消息 |
| user_profiles | 按 self_id、user_id 区分的用户综合画像 |
| user_profile_sources | 综合画像所使用的同一用户的行为观察 |

## 消息与会话的含义

两张消息表保留 time、self_id、post_type、message_type、sub_type、message_id、user_id、
message、raw_message、font、sender；群消息另外保留 group_id、anonymous。

`sender` 保持 JSON 对象：私聊含 user_id、nickname、sex、age；群消息还可含
card、area、level、role、title。字段尽力提供，不能假定一定完整或准确。
`anonymous` 保留 id、name、flag；匿名消息的身份字段不能当作真实用户资料。
嵌套字段保持在原对象中，不把匿名 id 或回复消息段 data.id 改成数据库主键 id。
`message` 存完整、有序的消息段数组，消息段继续使用 type、data 及各自的参数名。
如果事件使用字符串格式，采集时转换为消息段数组，原始内容仍保留在 raw_event/raw_message。
NoneBot 可能处理 event.message 中的 @ 等片段，原文采集应优先使用 event.original_message。

群会话按机器人与群号区分，同群不同发送者共用 conversation_id，消息各自保留 user_id。
私聊会话中的 user_id 表示对方 QQ，与 send_private_msg 的参数含义一致。
消息事件中的 user_id 表示发送者；发送消息的存储记录使用机器人 QQ 作为发送者。
因此 private_messages.peer_id 是必要的存储扩展，用于始终指向私聊对方，并关联 conversations.user_id。
私聊 sub_type=group 仍是群临时私聊，不归入群消息表。

主动发送记录标记 direction=outgoing，使用实际发送时间及发送结果的 message_id；
没有对应事件上报时 post_type、sub_type、font、sender、raw_event 可以明确写 NULL。
内部 id 与平台 message_id 不同；两张消息表的内部 id 也可能相同，引用时必须带消息表类型。
附件与来源表分别使用 private_message_id/group_message_id，每条记录只能选一个。
摘要边界、记忆来源、观察来源通过复合外键限制在同一个会话内。

## 资料、媒体与记忆

users 的标准资料来源于用户资料接口，生日等扩展参考本机 NapCat 的返回值。
缺失或无效占位资料不补造；生日允许缺少年份，真实日期有效性仍由应用检查。
群名片 card 保留在群消息 sender 中，不覆盖用户 nickname；群内 area 也不替代 QQ 所在地资料。

附件 file/url 提取自消息段 data，data 保留全部原参数；写入时保持提取列与 data 一致。
语音 type 为 record，不改名为 audio；file 等扩展消息段的类型原值保留。
图片、音频、视频文件本体存本地或对象存储，归档位置使用 storage_key，不能混入协议 file 字段。

原始消息不因摘要或上下文裁剪而删除。摘要更新成功后再裁剪模型上下文。
观察默认 source_only，综合画像默认 private_only；shared_style 仅用于允许跨场景共享的沟通风格。
应用仍需校验用户身份、机器人归属、查询权限，避免把私聊原文带入群回复。
RAG 检索来源必须包含会话、消息表类型与内部 ID；撤回、更新和删除还需同步处理向量索引。
建表只准备存储结构，消息采集、数据库存取与 RAG 索引功能仍待实现。

## 执行与验证记录

备份（相对于机器人项目根目录）：
`data/db_storage/backups/qqbot_before_onebot_fields_20261029T062146Z.sql`。
执行记录：`data/db_storage/backups/onebot_fields_receipt_20261029T062146Z.json`。

临时验证表和实际表均通过事务内模拟数据检查：会话唯一性、私聊/群聊隔离、
群内不同发言者、消息去重、媒体消息段、附件来源、摘要边界、记忆来源和画像关联。
非法会话目标、生日月份与跨会话引用被约束拒绝。实际表定义与 001 建表结果一致。
测试记录全部回滚；执行完成时 12 张表的业务记录数均为零。
