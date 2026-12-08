-- 完整建表定义：按 OneBot 11 字段命名，保留必要存储扩展；已于 2026-10-29 应用到 qqbot。
-- For empty-database initialization only. Do not rerun against existing tables.
-- MySQL 8.0.16+ / InnoDB / utf8mb4.
-- Protocol references:
-- https://github.com/botuniverse/onebot-11/blob/master/event/message.md
-- https://github.com/botuniverse/onebot-11/blob/master/message/segment.md
-- OneBot API: https://github.com/botuniverse/onebot-11/blob/master/api/public.md
-- QQ profile API: https://napcat.apifox.cn/226656970e0
-- Store all DATETIME values in UTC. No DROP/TRUNCATE or automatic startup execution.
-- QQ IDs are identifiers stored as decimal strings, not arithmetic values.

CREATE TABLE users (
    user_id VARCHAR(32) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY COMMENT 'OneBot 标准字段：用户 QQ 号',
    nickname VARCHAR(255) NULL COMMENT 'OneBot 标准字段：QQ 个人资料中的昵称，不是好友备注或群名片',
    sex ENUM('male', 'female', 'unknown') NOT NULL DEFAULT 'unknown' COMMENT 'OneBot 标准字段：QQ 资料接口返回的性别：男、女或未知',
    age SMALLINT UNSIGNED NULL COMMENT 'OneBot 标准字段：QQ 资料接口返回的年龄，未提供有效值时为 NULL',
    birthday_year SMALLINT UNSIGNED NULL COMMENT 'NapCat 扩展：QQ 资料中的生日年份，未提供时为 NULL',
    birthday_month TINYINT UNSIGNED NULL COMMENT 'NapCat 扩展：QQ 资料中的生日月份，范围为 1 到 12，未提供时为 NULL',
    birthday_day TINYINT UNSIGNED NULL COMMENT 'NapCat 扩展：QQ 资料中的生日日期，范围为 1 到 31，未提供时为 NULL',
    country VARCHAR(255) NULL COMMENT 'NapCat 扩展：QQ 个人资料中的所在地国家或地区，未提供时为 NULL',
    province VARCHAR(255) NULL COMMENT 'NapCat 扩展：QQ 个人资料中的所在地省份，未提供时为 NULL',
    city VARCHAR(255) NULL COMMENT 'NapCat 扩展：QQ 个人资料中的所在地城市，未提供时为 NULL',
    long_nick TEXT NULL COMMENT 'NapCat 扩展：QQ 个人资料中的个性签名，未提供时为 NULL',
    qq_profile JSON NULL COMMENT '存储扩展：最近获取到的 QQ 资料接口原始数据，用于保留未单独建列的字段',
    profile_fetched_at DATETIME(6) NULL COMMENT '存储扩展：最近成功获取 QQ 个人资料的 UTC 时间',
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) COMMENT '存储扩展：记录创建时间，使用 UTC',
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6) COMMENT '存储扩展：记录最后更新时间，使用 UTC',
    CONSTRAINT ck_user_birthday_year CHECK (birthday_year IS NULL OR birthday_year BETWEEN 1 AND 9999),
    CONSTRAINT ck_user_birthday_month CHECK (birthday_month IS NULL OR birthday_month BETWEEN 1 AND 12),
    CONSTRAINT ck_user_birthday_day CHECK (birthday_day IS NULL OR birthday_day BETWEEN 1 AND 31)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 两组会话唯一键分别用于去重和约束消息表的完整归属范围。
CREATE TABLE conversations (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY COMMENT '存储扩展：数据库内部会话 ID，不是 OneBot 消息 ID',
    self_id VARCHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL COMMENT 'OneBot 标准字段：机器人 QQ 号，取自事件 self_id',
    message_type ENUM('private', 'group') NOT NULL COMMENT 'OneBot 标准字段：消息类型，private 为私聊，group 为群聊',
    user_id VARCHAR(32) CHARACTER SET ascii COLLATE ascii_bin NULL COMMENT 'OneBot 标准标识：私聊对方 QQ 号，与发送私聊接口的 user_id 含义一致；群聊时为空',
    group_id VARCHAR(32) CHARACTER SET ascii COLLATE ascii_bin NULL COMMENT 'OneBot 标准字段：群号；私聊时为空',
    nickname VARCHAR(255) NULL COMMENT 'OneBot 标准字段：私聊对方昵称，取自用户资料；未知或群聊时为空',
    group_name VARCHAR(255) NULL COMMENT 'OneBot 标准字段：群名称，取自群信息接口；未知或私聊时为空',
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) COMMENT '存储扩展：会话记录创建时间，使用 UTC',
    UNIQUE KEY uq_conversation_private (self_id, message_type, user_id),
    UNIQUE KEY uq_conversation_group (self_id, message_type, group_id),
    UNIQUE KEY uq_conversation_private_scope (id, self_id, message_type, user_id),
    UNIQUE KEY uq_conversation_group_scope (id, self_id, message_type, group_id),
    CONSTRAINT ck_conversation_target CHECK (
        (message_type = 'private' AND user_id IS NOT NULL AND group_id IS NULL AND group_name IS NULL)
        OR (message_type = 'group' AND group_id IS NOT NULL AND user_id IS NULL AND nickname IS NULL)
    )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE private_messages (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY COMMENT '存储扩展：本表内部自增消息 ID，引用时必须区分私聊表与群消息表',
    conversation_id BIGINT UNSIGNED NOT NULL COMMENT '存储扩展：所属私聊会话 ID',
    `time` BIGINT NOT NULL COMMENT 'OneBot 标准字段：OneBot 原始事件时间戳，单位为 Unix 秒',
    self_id VARCHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL COMMENT 'OneBot 标准字段：当前机器人 QQ 号',
    post_type VARCHAR(32) NULL DEFAULT 'message' COMMENT 'OneBot 标准字段：原始上报类型，标准消息事件为 message；主动发出且无上报时为 NULL',
    message_type ENUM('private', 'group') NOT NULL DEFAULT 'private' COMMENT 'OneBot 标准字段：消息类型，本表固定为 private',
    sub_type ENUM('friend', 'group', 'other') NULL COMMENT 'OneBot 标准字段：私聊子类型：好友、群临时会话或其他；机器人发出时无法确定可为空',
    message_id BIGINT NULL COMMENT 'OneBot 标准字段：OneBot 平台消息 ID，允许负数；尚未获得平台 ID 时为 NULL',
    peer_id VARCHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL COMMENT '存储扩展：私聊对方 QQ 号；用于双向消息归属，不替换事件 user_id 发送者字段；关联 conversations.user_id',
    user_id VARCHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL COMMENT 'OneBot 标准字段：OneBot 原始发送者 QQ 标识；机器人发出时为机器人 QQ，匿名占位值不写入真实用户画像',
    message JSON NOT NULL COMMENT 'OneBot 标准字段：完整消息内容，统一存为有序消息段数组；原始字符串格式由采集代码转换',
    raw_message LONGTEXT NULL COMMENT 'OneBot 标准字段：OneBot 原始消息文本，未提供时为 NULL',
    font INT NULL COMMENT 'OneBot 标准字段：OneBot 原始字体编号，未提供时为 NULL',
    sender JSON NULL COMMENT 'OneBot 标准字段：发送者原始资料：user_id、nickname、sex、age；允许字段缺失',
    direction ENUM('incoming', 'outgoing') NOT NULL COMMENT '存储扩展：消息方向：机器人收到或机器人发出',
    text_content LONGTEXT NULL COMMENT '存储扩展：提取出的纯文字，便于检索，不能替代完整 message',
    raw_event JSON NULL COMMENT '存储扩展：原始事件及 NapCat 扩展字段；主动发送且无事件上报时可为空',
    reply_to_message_id BIGINT NULL COMMENT '存储扩展：本会话内被回复的 OneBot 平台消息 ID，不是本表内部 ID',
    recorded_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) COMMENT '存储扩展：应用保存该消息的 UTC 时间',
    recalled_at DATETIME(6) NULL COMMENT '存储扩展：消息撤回的 UTC 时间，未撤回时为 NULL',
    UNIQUE KEY uq_private_message_platform (conversation_id, message_id),
    UNIQUE KEY uq_private_message_scope (id, conversation_id),
    KEY ix_private_message_recent (conversation_id, `time`, id),
    KEY ix_private_message_sender (conversation_id, user_id, `time`, id),
    CONSTRAINT fk_private_message_conversation FOREIGN KEY (conversation_id, self_id, message_type, peer_id) REFERENCES conversations(id, self_id, message_type, user_id),
    CONSTRAINT ck_private_message_type CHECK (message_type = 'private'),
    CONSTRAINT ck_private_message_array CHECK (JSON_TYPE(message) = 'ARRAY')
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE group_messages (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY COMMENT '存储扩展：本表内部自增消息 ID，引用时必须区分私聊表与群消息表',
    conversation_id BIGINT UNSIGNED NOT NULL COMMENT '存储扩展：所属群聊会话 ID',
    `time` BIGINT NOT NULL COMMENT 'OneBot 标准字段：OneBot 原始事件时间戳，单位为 Unix 秒',
    self_id VARCHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL COMMENT 'OneBot 标准字段：当前机器人 QQ 号',
    post_type VARCHAR(32) NULL DEFAULT 'message' COMMENT 'OneBot 标准字段：原始上报类型，标准消息事件为 message；主动发出且无上报时为 NULL',
    message_type ENUM('private', 'group') NOT NULL DEFAULT 'group' COMMENT 'OneBot 标准字段：消息类型，本表固定为 group',
    sub_type ENUM('normal', 'anonymous', 'notice') NULL COMMENT 'OneBot 标准字段：群消息子类型：普通、匿名或系统提示；机器人发出时无法确定可为空',
    message_id BIGINT NULL COMMENT 'OneBot 标准字段：OneBot 平台消息 ID，允许负数；尚未获得平台 ID 时为 NULL',
    group_id VARCHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL COMMENT 'OneBot 标准字段：消息所在群号',
    user_id VARCHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL COMMENT 'OneBot 标准字段：OneBot 原始发送者 QQ 标识；机器人发出时为机器人 QQ，匿名占位值不写入真实用户画像',
    anonymous JSON NULL COMMENT 'OneBot 标准字段：群匿名信息：id、name、flag；非匿名消息为 NULL',
    message JSON NOT NULL COMMENT 'OneBot 标准字段：完整消息内容，统一存为有序消息段数组；原始字符串格式由采集代码转换',
    raw_message LONGTEXT NULL COMMENT 'OneBot 标准字段：OneBot 原始消息文本，未提供时为 NULL',
    font INT NULL COMMENT 'OneBot 标准字段：OneBot 原始字体编号，未提供时为 NULL',
    sender JSON NULL COMMENT 'OneBot 标准字段：发送者原始资料：user_id、nickname、card、sex、age、area、level、role、title；匿名时不作真实身份依据',
    direction ENUM('incoming', 'outgoing') NOT NULL COMMENT '存储扩展：消息方向：机器人收到或机器人发出',
    text_content LONGTEXT NULL COMMENT '存储扩展：提取出的纯文字，便于检索，不能替代完整 message',
    raw_event JSON NULL COMMENT '存储扩展：原始事件及 NapCat 扩展字段；主动发送且无事件上报时可为空',
    reply_to_message_id BIGINT NULL COMMENT '存储扩展：本会话内被回复的 OneBot 平台消息 ID，不是本表内部 ID',
    recorded_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) COMMENT '存储扩展：应用保存该消息的 UTC 时间',
    recalled_at DATETIME(6) NULL COMMENT '存储扩展：消息撤回的 UTC 时间，未撤回时为 NULL',
    UNIQUE KEY uq_group_message_platform (conversation_id, message_id),
    UNIQUE KEY uq_group_message_scope (id, conversation_id),
    KEY ix_group_message_recent (conversation_id, `time`, id),
    KEY ix_group_message_sender (conversation_id, user_id, `time`, id),
    CONSTRAINT fk_group_message_conversation FOREIGN KEY (conversation_id, self_id, message_type, group_id) REFERENCES conversations(id, self_id, message_type, group_id),
    CONSTRAINT ck_group_message_type CHECK (message_type = 'group'),
    CONSTRAINT ck_group_message_array CHECK (JSON_TYPE(message) = 'ARRAY')
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE attachments (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY COMMENT '存储扩展：数据库内部自增记录 ID',
    private_message_id BIGINT UNSIGNED NULL COMMENT '存储扩展：所属私聊消息的内部 ID，与 group_message_id 二选一',
    group_message_id BIGINT UNSIGNED NULL COMMENT '存储扩展：所属群消息的内部 ID，与 private_message_id 二选一',
    segment_index INT UNSIGNED NOT NULL COMMENT '存储扩展：在所属消息的 message 数组中的位置，从 0 开始',
    type VARCHAR(32) NOT NULL COMMENT 'OneBot 标准字段：消息段类型，如 image、record、video；语音使用 record，其他实现扩展类型保留原值',
    data JSON NULL COMMENT 'OneBot 标准字段：完整消息段参数对象，保留原始键名和值；可以为空',
    file TEXT NULL COMMENT 'OneBot 标准嵌套字段 data.file：媒体文件名或发送时的文件参数，不是应用归档路径',
    url TEXT NULL COMMENT 'OneBot 标准嵌套字段 data.url：媒体下载地址，未提供时为空；链接可能过期',
    storage_backend ENUM('local', 'object') NOT NULL DEFAULT 'local' COMMENT '存储扩展：存储方式：local 为本地文件，object 为对象存储',
    storage_key VARCHAR(1024) NULL COMMENT '存储扩展：应用管理的本地文件路径或对象存储键',
    mime_type VARCHAR(255) NULL COMMENT '存储扩展：识别到的文件 MIME 类型，未知为 NULL',
    size_bytes BIGINT UNSIGNED NULL COMMENT '存储扩展：文件大小，单位为字节，未知为 NULL',
    sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NULL COMMENT '存储扩展：已存储文件的 SHA-256 摘要，使用十六进制字符串',
    status ENUM('pending', 'stored', 'failed', 'unavailable') NOT NULL DEFAULT 'pending' COMMENT '存储扩展：文件获取状态：待处理、已存储、失败或不可获取',
    extracted_text LONGTEXT NULL COMMENT '存储扩展：图片识别文字、语音转写或媒体描述，可为空',
    metadata JSON NULL COMMENT '存储扩展：媒体宽高、时长和内容提取信息等扩展资料，可为空',
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) COMMENT '存储扩展：记录创建时间，使用 UTC',
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6) COMMENT '存储扩展：记录最后更新时间，使用 UTC',
    UNIQUE KEY uq_attachment_private_position (private_message_id, segment_index),
    UNIQUE KEY uq_attachment_group_position (group_message_id, segment_index),
    KEY ix_attachment_hash (sha256),
    KEY ix_attachment_pending (status, id),
    CONSTRAINT fk_attachment_private_message FOREIGN KEY (private_message_id) REFERENCES private_messages(id),
    CONSTRAINT fk_attachment_group_message FOREIGN KEY (group_message_id) REFERENCES group_messages(id),
    CONSTRAINT ck_attachment_parent CHECK ((private_message_id IS NOT NULL AND group_message_id IS NULL) OR (private_message_id IS NULL AND group_message_id IS NOT NULL)),
    CONSTRAINT ck_attachment_stored CHECK (status <> 'stored' OR storage_key IS NOT NULL)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE conversation_summaries (
    conversation_id BIGINT UNSIGNED PRIMARY KEY COMMENT '存储扩展：数据库内部会话 ID，用于确定来源和检索范围',
    summary LONGTEXT NOT NULL COMMENT '存储扩展：当前会话较早聊天记录的摘要',
    last_private_message_id BIGINT UNSIGNED NULL COMMENT '存储扩展：私聊摘要覆盖到的最后一条私聊内部消息 ID，与群消息边界二选一',
    last_group_message_id BIGINT UNSIGNED NULL COMMENT '存储扩展：群摘要覆盖到的最后一条群内部消息 ID，与私聊消息边界二选一',
    revision BIGINT UNSIGNED NOT NULL DEFAULT 1 COMMENT '存储扩展：摘要版本号，用于并发更新检查，也可按会话串行更新',
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6) COMMENT '存储扩展：记录最后更新时间，使用 UTC',
    CONSTRAINT fk_summary_conversation FOREIGN KEY (conversation_id) REFERENCES conversations(id),
    CONSTRAINT fk_summary_private_boundary FOREIGN KEY (last_private_message_id, conversation_id) REFERENCES private_messages(id, conversation_id),
    CONSTRAINT fk_summary_group_boundary FOREIGN KEY (last_group_message_id, conversation_id) REFERENCES group_messages(id, conversation_id),
    CONSTRAINT ck_summary_boundary CHECK ((last_private_message_id IS NOT NULL AND last_group_message_id IS NULL) OR (last_private_message_id IS NULL AND last_group_message_id IS NOT NULL))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE memories (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY COMMENT '存储扩展：数据库内部自增记录 ID',
    conversation_id BIGINT UNSIGNED NOT NULL COMMENT '存储扩展：记忆所属会话，检索必须限定范围，不能仅按用户全局查询',
    user_id VARCHAR(32) CHARACTER SET ascii COLLATE ascii_bin NULL COMMENT 'OneBot 标准标识复用：记忆涉及的用户 QQ 号，不针对特定用户时为 NULL',
    content LONGTEXT NOT NULL COMMENT '存储扩展：从聊天中提炼的事实或事件，不是原始聊天全文',
    memory_type ENUM('fact', 'preference', 'event', 'other') NOT NULL DEFAULT 'fact' COMMENT '存储扩展：记忆类型：事实、偏好、事件或其他',
    confidence DECIMAL(4,3) NULL COMMENT '存储扩展：模型估计的置信度，不代表已经核实',
    status ENUM('active', 'superseded', 'deleted') NOT NULL DEFAULT 'active' COMMENT '存储扩展：记录状态：有效、已被新记录替代或已删除',
    valid_from DATETIME(6) NULL COMMENT '存储扩展：记忆内容开始生效的 UTC 时间，未知可为空',
    valid_until DATETIME(6) NULL COMMENT '存储扩展：记忆内容失效的 UTC 时间，未知可为空',
    revision BIGINT UNSIGNED NOT NULL DEFAULT 1 COMMENT '存储扩展：记录版本号，用于并发更新检查和索引同步',
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) COMMENT '存储扩展：记录创建时间，使用 UTC',
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6) COMMENT '存储扩展：记录最后更新时间，使用 UTC',
    UNIQUE KEY uq_memory_scope (id, conversation_id),
    KEY ix_memory_scope (conversation_id, status, id),
    KEY ix_memory_subject (conversation_id, user_id, id),
    KEY ix_memory_updated (updated_at, id),
    CONSTRAINT fk_memory_conversation FOREIGN KEY (conversation_id) REFERENCES conversations(id),
    CONSTRAINT fk_memory_subject FOREIGN KEY (user_id) REFERENCES users(user_id),
    CONSTRAINT ck_memory_confidence CHECK (confidence IS NULL OR confidence BETWEEN 0 AND 1),
    CONSTRAINT ck_memory_validity CHECK (valid_from IS NULL OR valid_until IS NULL OR valid_until >= valid_from)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE memory_sources (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY COMMENT '存储扩展：来源关联记录的内部自增 ID',
    memory_id BIGINT UNSIGNED NOT NULL COMMENT '存储扩展：由这些原始消息支持的长期记忆 ID',
    conversation_id BIGINT UNSIGNED NOT NULL COMMENT '存储扩展：来源会话 ID，必须与原始消息及关联记录的会话一致',
    private_message_id BIGINT UNSIGNED NULL COMMENT '存储扩展：作为依据的私聊消息内部 ID，与 group_message_id 二选一',
    group_message_id BIGINT UNSIGNED NULL COMMENT '存储扩展：作为依据的群消息内部 ID，与 private_message_id 二选一',
    UNIQUE KEY uq_memory_source_private (memory_id, private_message_id),
    UNIQUE KEY uq_memory_source_group (memory_id, group_message_id),
    CONSTRAINT fk_memory_source_owner FOREIGN KEY (memory_id, conversation_id) REFERENCES memories(id, conversation_id),
    CONSTRAINT fk_memory_source_private FOREIGN KEY (private_message_id, conversation_id) REFERENCES private_messages(id, conversation_id),
    CONSTRAINT fk_memory_source_group FOREIGN KEY (group_message_id, conversation_id) REFERENCES group_messages(id, conversation_id),
    CONSTRAINT ck_memory_source_parent CHECK ((private_message_id IS NOT NULL AND group_message_id IS NULL) OR (private_message_id IS NULL AND group_message_id IS NOT NULL))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE profile_observations (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY COMMENT '存储扩展：数据库内部自增记录 ID',
    user_id VARCHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL COMMENT 'OneBot 标准标识复用：被描述用户的 QQ 号',
    conversation_id BIGINT UNSIGNED NOT NULL COMMENT '存储扩展：观察到该行为的来源会话 ID',
    description TEXT NOT NULL COMMENT '存储扩展：来源会话中的行为观察，属于可修正的判断',
    confidence DECIMAL(4,3) NULL COMMENT '存储扩展：估计置信度，范围为 0 到 1，未知为 NULL',
    usage_scope ENUM('source_only', 'private_only', 'shared_style') NOT NULL DEFAULT 'source_only' COMMENT '存储扩展：允许使用范围：仅来源会话、仅私聊或明确允许跨场景使用的沟通风格',
    status ENUM('active', 'superseded', 'deleted') NOT NULL DEFAULT 'active' COMMENT '存储扩展：记录状态：有效、已被新记录替代或已删除',
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) COMMENT '存储扩展：记录创建时间，使用 UTC',
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6) COMMENT '存储扩展：记录最后更新时间，使用 UTC',
    UNIQUE KEY uq_observation_scope (id, conversation_id),
    UNIQUE KEY uq_observation_user (id, user_id),
    KEY ix_observation_user_scope (user_id, conversation_id, status),
    CONSTRAINT fk_observation_user FOREIGN KEY (user_id) REFERENCES users(user_id),
    CONSTRAINT fk_observation_conversation FOREIGN KEY (conversation_id) REFERENCES conversations(id),
    CONSTRAINT ck_observation_confidence CHECK (confidence IS NULL OR confidence BETWEEN 0 AND 1)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE profile_observation_sources (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY COMMENT '存储扩展：来源关联记录的内部自增 ID',
    observation_id BIGINT UNSIGNED NOT NULL COMMENT '存储扩展：由这些原始消息支持的人物观察 ID',
    conversation_id BIGINT UNSIGNED NOT NULL COMMENT '存储扩展：来源会话 ID，必须与原始消息及关联记录的会话一致',
    private_message_id BIGINT UNSIGNED NULL COMMENT '存储扩展：作为依据的私聊消息内部 ID，与 group_message_id 二选一',
    group_message_id BIGINT UNSIGNED NULL COMMENT '存储扩展：作为依据的群消息内部 ID，与 private_message_id 二选一',
    UNIQUE KEY uq_observation_source_private (observation_id, private_message_id),
    UNIQUE KEY uq_observation_source_group (observation_id, group_message_id),
    CONSTRAINT fk_observation_source_owner FOREIGN KEY (observation_id, conversation_id) REFERENCES profile_observations(id, conversation_id),
    CONSTRAINT fk_observation_source_private FOREIGN KEY (private_message_id, conversation_id) REFERENCES private_messages(id, conversation_id),
    CONSTRAINT fk_observation_source_group FOREIGN KEY (group_message_id, conversation_id) REFERENCES group_messages(id, conversation_id),
    CONSTRAINT ck_observation_source_parent CHECK ((private_message_id IS NOT NULL AND group_message_id IS NULL) OR (private_message_id IS NULL AND group_message_id IS NOT NULL))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE user_profiles (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY COMMENT '存储扩展：数据库内部自增记录 ID',
    self_id VARCHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL COMMENT 'OneBot 标准标识复用：拥有这条画像记录的机器人 QQ 号',
    user_id VARCHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL COMMENT 'OneBot 标准标识复用：被描述用户的 QQ 号',
    summary LONGTEXT NOT NULL COMMENT '存储扩展：综合不同场景的人物画像，属于可修正的判断，不是确定诊断',
    usage_scope ENUM('private_only', 'shared_style') NOT NULL DEFAULT 'private_only' COMMENT '存储扩展：允许使用范围：仅私聊或明确允许跨场景使用的沟通风格',
    revision BIGINT UNSIGNED NOT NULL DEFAULT 1 COMMENT '存储扩展：记录版本号，用于并发更新检查和索引同步',
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6) COMMENT '存储扩展：记录最后更新时间，使用 UTC',
    UNIQUE KEY uq_profile_bot_user (self_id, user_id),
    UNIQUE KEY uq_profile_user (id, user_id),
    CONSTRAINT fk_profile_user FOREIGN KEY (user_id) REFERENCES users(user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE user_profile_sources (
    profile_id BIGINT UNSIGNED NOT NULL COMMENT '存储扩展：这条人物观察所支持的内部综合画像 ID',
    observation_id BIGINT UNSIGNED NOT NULL COMMENT '存储扩展：数据库内部人物观察 ID',
    user_id VARCHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL COMMENT 'OneBot 标准标识复用：被描述用户的 QQ 号',
    PRIMARY KEY (profile_id, observation_id),
    CONSTRAINT fk_profile_source_profile FOREIGN KEY (profile_id, user_id) REFERENCES user_profiles(id, user_id),
    CONSTRAINT fk_profile_source_observation FOREIGN KEY (observation_id, user_id) REFERENCES profile_observations(id, user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
