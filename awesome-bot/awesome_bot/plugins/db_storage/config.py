from pathlib import Path

from pydantic import BaseModel, Field


class Config(BaseModel):
    mysql_host: str
    mysql_port: int
    mysql_user: str
    mysql_password: str
    mysql_db: str
    redis_host: str = "127.0.0.1"
    redis_port: int = 6379
    redis_user: str = "default"
    redis_password: str | None = None
    redis_db: int = 0
    redis_recent_limit: int = Field(default=50, ge=1, le=100)
    redis_recent_ttl: int = Field(default=43200, ge=1)
    chroma_enabled: bool
    chroma_path: Path
    chroma_collection: str
    embedding_model_path: Path
    embedding_cpu_threads: int
    embedding_query_prefix: str
    rag_top_k: int = Field(default=10, ge=1, le=20)
    rag_recent_message_limit: int = Field(default=200, ge=1, le=1000)
