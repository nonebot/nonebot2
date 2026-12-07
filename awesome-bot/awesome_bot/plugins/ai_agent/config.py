from pydantic import BaseModel, Field


class Config(BaseModel):
    chat_api_key: str
    chat_base_url: str
    chat_model: str
    # 可在 .env 中用 CHAT_HISTORY_LIMIT / CHAT_HISTORY_MAX_CHARS 覆盖。
    chat_history_limit: int = Field(default=30, ge=1, le=100)
    chat_history_max_chars: int = Field(default=12000, ge=1000, le=100000)
    group_reply_timeout_seconds: float = Field(default=12.0, ge=1, le=120)
    memory_auto_enabled: bool = True
    memory_structured_output: bool = False
