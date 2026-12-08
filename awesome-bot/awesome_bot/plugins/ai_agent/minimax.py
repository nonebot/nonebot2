"""Settings and common request options for the MiniMax API."""

from typing import Literal

from pydantic import BaseModel, Field, SecretStr


class MiniMaxConfig(BaseModel):
    minimax_enabled: bool = False
    minimax_base_url: Literal["https://api.minimax.cn", "https://api.minimax.io"] = (
        "https://api.minimax.cn"
    )
    minimax_api_key: SecretStr = SecretStr("")
    minimax_chat_model: str = "MiniMax-M3"
    minimax_stt_model: str = "asr-1.0"
    minimax_tts_model: str = "speech-2.8-turbo"
    minimax_tts_voice: str = "Chinese (Mandarin)_Warm_Girl"
    minimax_image_model: str = "MiniMax-H3-Image"
    minimax_video_model: str = "MiniMax-H3"
    minimax_media_allowed_users: set[str] = Field(default_factory=set)

    def minimax_headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.minimax_api_key.get_secret_value()}"}


def reasoning_options(model: str) -> dict[str, str | dict[str, str]] | None:
    if model == "MiniMax-M3":
        return {"thinking": {"type": "disabled"}}
    if model == "MiniMax-M3.1-Flash":
        return {"reasoning_effort": "low"}
    return None
