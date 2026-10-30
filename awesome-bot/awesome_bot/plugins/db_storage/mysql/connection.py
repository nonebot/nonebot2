from ..config import Config
from nonebot import get_plugin_config, get_driver, logger
from databases import Database
import nonebot
from urllib.parse import quote

config=get_plugin_config(Config)
driver = get_driver()
mysql_opened = False


username = quote(config.mysql_user, safe="")
password = quote(config.mysql_password, safe="")
database_name = quote(config.mysql_db, safe="")

mysql_pool = Database(
    f"mysql+aiomysql://{username}:{password}"
    f"@{config.mysql_host}:{config.mysql_port}/{database_name}"
    "?charset=utf8mb4"
)

@driver.on_startup
async def connect_to_mysql():
    global mysql_opened
    await mysql_pool.connect()
    mysql_opened = True
    await mysql_pool.fetch_val("SELECT 1")
    nonebot.logger.info("MySQL 连接成功")


@driver.on_shutdown
async def free_db():
    global mysql_opened
    if mysql_opened:
        await mysql_pool.disconnect()
        mysql_opened = False
        nonebot.logger.info("MySQL 断开连接")
