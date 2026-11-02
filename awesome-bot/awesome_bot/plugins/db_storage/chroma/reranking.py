"""向量召回后的本地 BGE Cross-Encoder 重排，不修改原有向量索引。"""

import asyncio
import math
import threading
from typing import Any

from nonebot import get_plugin_config, logger

from ..config import Config  # noqa: TID252

config = get_plugin_config(Config)
_model = None
_tokenizer = None
_lock = threading.Lock()
_MAX_LENGTH = 512


def _load_model() -> tuple[Any, Any]:
    global _model, _tokenizer
    if _model is not None:
        return _model, _tokenizer
    path = config.rag_rerank_model_path
    if path is None or not path.expanduser().is_dir():
        error = "请将 RAG_RERANK_MODEL_PATH 配置为本地重排模型目录"
        raise ValueError(error)

    import torch
    from transformers import AutoModelForSequenceClassification, AutoTokenizer

    logger.info("正在加载本地 RAG 重排模型（CPU）")
    torch.set_num_threads(config.embedding_cpu_threads)
    model_dir = str(path.expanduser().resolve())
    tokenizer = AutoTokenizer.from_pretrained(
        model_dir,
        local_files_only=True,
        trust_remote_code=False,
    )
    model = AutoModelForSequenceClassification.from_pretrained(
        model_dir,
        local_files_only=True,
        trust_remote_code=False,
        use_safetensors=True,
    )
    if model.config.num_labels != 1:
        error = "重排模型必须为每个问题和消息输出一个相关性分数"
        raise ValueError(error)
    model.to("cpu").eval()
    _tokenizer, _model = tokenizer, model
    logger.info("RAG 重排模型加载完成")
    return model, tokenizer


def _rank(query: str, messages: list[dict]) -> list[dict]:
    import torch

    # 同步推理在线程中执行；复用模型，串行保护并发推理和首次加载。
    with _lock:
        model, tokenizer = _load_model()
        query_length = len(tokenizer(query, add_special_tokens=False)["input_ids"])
        special = tokenizer.num_special_tokens_to_add(pair=True)
        if query_length + special >= _MAX_LENGTH:
            error = "查询超过重排模型的输入上限，请缩短查询"
            raise ValueError(error)

        ranked = []
        with torch.inference_mode():
            for start in range(0, len(messages), config.rag_rerank_batch_size):
                batch = messages[start : start + config.rag_rerank_batch_size]
                texts = [item["content"] for item in batch]
                tokens = tokenizer(
                    texts,
                    add_special_tokens=False,
                    truncation=False,
                    verbose=False,
                )["input_ids"]
                inputs = tokenizer(
                    [query] * len(batch),
                    texts,
                    padding=True,
                    truncation="only_second",
                    max_length=_MAX_LENGTH,
                    return_tensors="pt",
                )
                scores = model(**inputs).logits.reshape(-1).float().tolist()
                if len(scores) != len(batch) or not all(
                    math.isfinite(s) for s in scores
                ):
                    error = "重排模型返回了无效分数"
                    raise ValueError(error)
                for item, score, text_tokens in zip(batch, scores, tokens):
                    ranked.append(
                        {
                            **item,
                            "rerank_score": score,
                            "rerank_truncated": query_length
                            + special
                            + len(text_tokens)
                            > _MAX_LENGTH,
                        }
                    )
        # 稳定排序：分数相同时保留向量召回顺序。分数是原始 logits，不是概率。
        return sorted(ranked, key=lambda item: item["rerank_score"], reverse=True)


async def rerank_messages(query: str, messages: list[dict]) -> list[dict]:
    if not messages:
        return []
    if not isinstance(query, str) or not query.strip():
        raise ValueError("重排查询不能为空")
    return await asyncio.to_thread(_rank, query.strip(), messages)
