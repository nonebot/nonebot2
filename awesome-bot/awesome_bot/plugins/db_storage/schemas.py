"""存储接口共享的数据结构；会话范围由应用从事件确定，不能交给模型填写。"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ConversationScope(BaseModel):
    model_config = ConfigDict(frozen=True)

    self_id: str = Field(pattern=r"^[0-9]+$")
    conversation_id: int = Field(gt=0)
    message_type: Literal["private", "group"]


class MemoryHit(BaseModel):
    memory_id: int
    content: str
    distance: float


