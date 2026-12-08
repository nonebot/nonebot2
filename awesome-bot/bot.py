"""NoneBot startup entry point used by ``nb run``."""

import os
from pathlib import Path

import nonebot
from nonebot.adapters.onebot.v11 import Adapter


def main() -> None:
    # meme_generator's native home-directory lookup can fail on Windows.
    if "MEME_HOME" not in os.environ:
        os.environ["MEME_HOME"] = str(Path.home() / ".meme_generator")

    nonebot.init()
    nonebot.get_driver().register_adapter(Adapter)
    nonebot.load_builtin_plugin("echo")
    # nb run 以工作目录为准读取项目配置，从 awesome-bot 启动才能加载这份插件表。
    nonebot.load_from_toml("pyproject.toml")
    nonebot.run()


if __name__ == "__main__":
    main()
