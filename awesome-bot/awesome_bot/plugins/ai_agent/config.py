from __future__ import annotations

from pydantic import Field, model_validator

from .minimax import MiniMaxConfig


class Config(MiniMaxConfig):
    chat_api_key: str = Field(default="", repr=False)
    chat_base_url: str = ""
    chat_model: str = ""
    # 可在 .env 中用 CHAT_HISTORY_LIMIT / CHAT_HISTORY_MAX_CHARS 覆盖。
    chat_history_limit: int = Field(default=30, ge=1, le=100)
    chat_history_max_chars: int = Field(default=12000, ge=1000, le=100000)
    chat_sticker_chance: float = Field(default=0.10, ge=0, le=1)
    group_reply_timeout_seconds: float = Field(default=12.0, ge=1, le=120)
    group_proactive_reply_enabled: bool = False
    group_topic_cooldown_seconds: float = Field(default=30.0, ge=0, le=600)
    group_idle_chat_seconds: float = Field(default=0.0, ge=0, le=86400)
    memory_auto_enabled: bool = True
    memory_structured_output: bool = False

    @model_validator(mode="after")
    def use_minimax(self) -> Config:
        # 共用聊天客户端，启用 MiniMax 后以统一的供应商配置为准。
        if self.minimax_enabled:
            self.chat_api_key = self.minimax_api_key.get_secret_value()
            self.chat_base_url = f"{self.minimax_base_url}/v1"
            self.chat_model = self.minimax_chat_model
            self.memory_structured_output = False
        return self
