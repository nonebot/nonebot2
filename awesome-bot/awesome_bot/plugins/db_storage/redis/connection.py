"""Redis 客户端与生命周期管理，供其他插件保存临时状态。"""

from nonebot import get_driver, get_plugin_config, logger
from redis.asyncio import Redis

from ..config import Config  # noqa: TID252 -- 与插件内的 MySQL 模块保持相同导入方式。

config = get_plugin_config(Config)
driver = get_driver()

# 客户端按需建立连接；全插件复用一个连接池。
redis_pool = Redis(
    host=config.redis_host,
    port=config.redis_port,
    username=config.redis_user,
    password=config.redis_password,
    db=config.redis_db,
    decode_responses=True,
    socket_connect_timeout=5,
    socket_timeout=5,
    health_check_interval=30,
    max_connections=20,
)


@driver.on_startup
async def connect_redis() -> None:
    try:
        await redis_pool.ping()
    except Exception:
        await redis_pool.aclose()
        logger.error("Redis 连接失败，请检查服务和 REDIS 配置")
        raise
    logger.info("Redis 连接成功")


@driver.on_shutdown
async def close_redis() -> None:
    await redis_pool.aclose()
    logger.info("Redis 连接已关闭")
