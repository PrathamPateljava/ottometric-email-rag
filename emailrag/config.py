"""Central configuration.

Every setting can be overridden with an environment variable prefixed
``EMAILRAG_`` (e.g. ``EMAILRAG_LLM_MODEL=mistral``) or via a ``.env`` file.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="EMAILRAG_", env_file=PROJECT_ROOT / ".env", extra="ignore"
    )

    # --- Postgres / pgvector ---
    # User requests run as the restricted `emailrag_app` role, which is
    # subject to row-level security. Schema setup and cross-user admin views
    # use the admin (owner) connection. See db.py for the isolation model.
    database_url: str = "postgresql://emailrag_app@/emailrag"
    admin_database_url: str = "postgresql:///emailrag"

    # --- Embeddings (HuggingFace, run locally via sentence-transformers) ---
    embedding_model: str = "Qwen/Qwen3-Embedding-0.6B"
    embedding_dim: int = 1024
    embedding_max_seq_length: int = 1024
    embedding_batch_size: int = 16
    # Prompt name used for *queries* (Qwen3-Embedding is asymmetric: documents
    # are embedded raw, queries get an instruction prefix). Empty = none.
    embedding_query_prompt: str = "query"

    # --- Reranker (cross-encoder) ---
    # Chosen by benchmark (see ARCHITECTURE.md): on CPU, MiniLM-L12 reranks 20
    # candidates in ~0.2 s vs ~7 s for bge-reranker-v2-m3, at equal quality here.
    reranker_model: str = "cross-encoder/ms-marco-MiniLM-L12-v2"
    use_reranker: bool = True

    # --- LLM (served by Ollama) ---
    ollama_host: str = "http://localhost:11434"
    # 4B by default: 2.3x faster end to end than 9B (p50 6 s vs 14 s) with
    # near-identical answers on the evaluation set; set qwen3.5:9b for the
    # most careful answers if latency matters less (see ARCHITECTURE.md).
    llm_model: str = "qwen3.5:4b"
    llm_num_ctx: int = 8192
    llm_temperature: float = 0.1
    # Turn the question into structured filters (sender/date/intent).
    use_query_analysis: bool = True
    # "rules" (default: ~1 ms, deterministic) or "llm" (~3.5 s on a 9B model).
    # See ARCHITECTURE.md for the comparison.
    query_analysis_mode: str = "rules"
    # Model for that extraction step. It's a small structured-output task, so a
    # much smaller model works and avoids ~3 s of 9B decoding. Empty = llm_model.
    analysis_model: str = ""
    # Upper bound on answer length (tokens); decoding time is linear in it.
    max_answer_tokens: int = 400

    # --- Chunking ---
    chunk_words: int = 300
    chunk_overlap_words: int = 50

    # --- Retrieval ---
    candidates_per_retriever: int = 40  # top-N from vector and from full-text
    rerank_candidates: int = 20  # fused candidates passed to the reranker
    context_chunks: int = 6  # max chunks given to the LLM
    # After reranking, drop chunks scoring more than this below the best one
    # (cross-encoder logits; relevant ≈ 0…8, off-topic ≈ -8…-11). Fewer
    # irrelevant chunks = shorter prompt = faster first token. Not applied to
    # "summary" questions, which need breadth. <= 0 disables it.
    # OFF by default: it cut time-to-first-token 4.0 s -> 2.8 s, but MiniLM
    # scored the one email answering "Are we over budget on cloud costs?"
    # (it says "AWS", not "cloud") 8 points below the top hit, so it was
    # trimmed and the answer turned wrong. Re-evaluate with a stronger reranker.
    rerank_margin: float = 0.0
    min_context_chunks: int = 2
    rrf_k: int = 60  # reciprocal-rank-fusion constant

    # --- Device for embedding / reranking models ---
    # "cpu" by default: on Apple Silicon the GPU shares unified memory with the
    # Ollama LLM, and running these models on MPS next to it caused heavy
    # swapping (query embedding 54 ms -> 14 s). On CPU in fp32 they are fast
    # and predictable. Use "auto" on a machine with a dedicated GPU.
    device: str = "cpu"  # auto | mps | cuda | cpu

    data_dir: Path = PROJECT_ROOT / "data"


@lru_cache
def get_settings() -> Settings:
    return Settings()
