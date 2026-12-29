"""Local embedding + reranking models (HuggingFace via sentence-transformers).

Models are loaded lazily and cached for the life of the process because
loading takes seconds while a single query embedding takes milliseconds.
"""

from __future__ import annotations

import logging
from functools import lru_cache

import numpy as np

from .config import get_settings

log = logging.getLogger(__name__)


def resolve_device(preference: str) -> str:
    if preference != "auto":
        return preference
    import torch

    if torch.backends.mps.is_available():
        return "mps"
    if torch.cuda.is_available():
        return "cuda"
    return "cpu"


def _model_kwargs(device: str) -> dict:
    # Several checkpoints ship in bf16, which is slow on most CPUs; fp32 is
    # ~3x faster there. Accelerators keep the checkpoint's native dtype.
    if device == "cpu":
        import torch

        return {"dtype": torch.float32}
    return {}


@lru_cache
def _embedder():
    from sentence_transformers import SentenceTransformer

    s = get_settings()
    device = resolve_device(s.device)
    log.info("Loading embedding model %s on %s", s.embedding_model, device)
    model = SentenceTransformer(s.embedding_model, device=device, model_kwargs=_model_kwargs(device))
    model.max_seq_length = s.embedding_max_seq_length
    dim = model.get_embedding_dimension()
    if dim != s.embedding_dim:
        raise ValueError(
            f"{s.embedding_model} produces {dim}-d vectors but EMBEDDING_DIM={s.embedding_dim}. "
            "Update the setting and re-create the schema."
        )
    return model


@lru_cache
def _reranker():
    from sentence_transformers import CrossEncoder

    s = get_settings()
    device = resolve_device(s.device)
    log.info("Loading reranker %s on %s", s.reranker_model, device)
    return CrossEncoder(s.reranker_model, device=device, max_length=512, model_kwargs=_model_kwargs(device))


def embed_documents(texts: list[str]) -> np.ndarray:
    s = get_settings()
    return _embedder().encode(
        texts, batch_size=s.embedding_batch_size, normalize_embeddings=True, show_progress_bar=len(texts) > 64
    )


def embed_query(text: str) -> np.ndarray:
    s = get_settings()
    model = _embedder()
    kwargs = {}
    if s.embedding_query_prompt and s.embedding_query_prompt in (model.prompts or {}):
        kwargs["prompt_name"] = s.embedding_query_prompt
    return model.encode([text], normalize_embeddings=True, **kwargs)[0]


def rerank(query: str, passages: list[str]) -> list[float]:
    if not passages:
        return []
    scores = _reranker().predict([(query, p) for p in passages], batch_size=16)
    return [float(x) for x in scores]


def warm_up(reranker: bool = True) -> None:
    """Load models ahead of time so the first query's latency is representative."""
    embed_query("warm up")
    if reranker:
        rerank("warm up", ["warm up"])
