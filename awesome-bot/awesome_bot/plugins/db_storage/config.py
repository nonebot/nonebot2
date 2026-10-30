from pydantic import BaseModel
from pathlib import Path

class Config(BaseModel):
    mysql_host: str
    mysql_port: int
    mysql_user: str
    mysql_password: str
    mysql_db: str
    chroma_enabled: bool
    chroma_path: Path
    chroma_collection: str
    embedding_model_path: Path
    embedding_cpu_threads: int
    embedding_query_prefix: str
