"""
NirovaAI — Text Embedder (Jina AI v3 + optional local fallback)
================================================================
Primary cloud embedder: Jina AI `jina-embeddings-v3` (free 10M tokens,
multilingual Bangla + English, Matryoshka 512-dim, zero local RAM).

Task-specific adapters for RAG:
- Passages (docs/PDFs): task = "retrieval.passage"
- Queries (user chat):  task = "retrieval.query"

Keeps backward-compatible lazy local SentenceTransformer helpers when
PRELOAD_EMBEDDER=true.
"""

from __future__ import annotations

import logging
from typing import List

import httpx

from app.core.config import settings

log = logging.getLogger(__name__)

JINA_EMBEDDINGS_URL = "https://api.jina.ai/v1/embeddings"
_model = None


def jina_enabled() -> bool:
    return bool((settings.JINA_API_KEY or "").strip())


def active_embedding_spec() -> dict:
    """Return active embedding provider metadata so vectors are never mixed."""
    if jina_enabled():
        return {
            "provider": "jina",
            "model": settings.JINA_EMBED_MODEL,
            "dimensions": int(settings.JINA_EMBED_DIMENSIONS),
        }
    if _model is not None:
        return {
            "provider": "local",
            "model": "paraphrase-multilingual-MiniLM-L12-v2",
            "dimensions": 384,
        }
    return {"provider": "none", "model": "", "dimensions": 0}


async def _jina_embed(texts: list[str], *, task: str) -> list[list[float]]:
    if not jina_enabled():
        return []
    cleaned = [str(t or "").strip()[:8000] for t in texts if str(t or "").strip()]
    if not cleaned:
        return []

    headers = {
        "Authorization": f"Bearer {settings.JINA_API_KEY.strip()}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": settings.JINA_EMBED_MODEL,
        "task": task,
        "dimensions": int(settings.JINA_EMBED_DIMENSIONS),
        "input": cleaned,
    }

    async with httpx.AsyncClient(timeout=20.0) as client:
        response = await client.post(JINA_EMBEDDINGS_URL, json=payload, headers=headers)
        response.raise_for_status()
        data = response.json()

    items = data.get("data") or []
    items.sort(key=lambda item: int(item.get("index", 0)))
    return [item["embedding"] for item in items if isinstance(item.get("embedding"), list)]


async def embed_passages_async(texts: list[str], *, batch_size: int = 32) -> tuple[list[list[float]], dict]:
    """Embed document chunks via Jina AI (task=retrieval.passage) with batching."""
    if not texts:
        return [], active_embedding_spec()

    if jina_enabled():
        all_vectors: list[list[float]] = []
        for i in range(0, len(texts), batch_size):
            batch = texts[i : i + batch_size]
            vecs = await _jina_embed(batch, task="retrieval.passage")
            if len(vecs) != len(batch):
                raise RuntimeError("Jina AI returned unexpected embedding count")
            all_vectors.extend(vecs)
        return all_vectors, active_embedding_spec()

    if _model is not None:
        return embed_batch(texts), active_embedding_spec()

    return [], {"provider": "none", "model": "", "dimensions": 0}


async def embed_query_async(text: str) -> tuple[list[float], dict]:
    """Embed a single user search query (task=retrieval.query)."""
    clean = (text or "").strip()
    if not clean:
        return [], active_embedding_spec()

    if jina_enabled():
        try:
            vecs = await _jina_embed([clean], task="retrieval.query")
            if vecs:
                return vecs[0], active_embedding_spec()
        except Exception as exc:
            log.warning(f"Jina query embedding failed, falling back to lexical RAG: {exc}")
            return [], {"provider": "none", "model": "", "dimensions": 0}

    if _model is not None:
        try:
            return embed_text(clean), active_embedding_spec()
        except Exception as exc:
            log.warning(f"Local query embedding failed: {exc}")

    return [], {"provider": "none", "model": "", "dimensions": 0}


# ── Optional legacy local SentenceTransformer helpers ─────────

def load_embedder():
    """Load the local multilingual embedding model (only when PRELOAD_EMBEDDER=true)."""
    global _model
    from sentence_transformers import SentenceTransformer

    log.info("Loading multilingual embedding model (~120MB, first time only)...")
    _model = SentenceTransformer("paraphrase-multilingual-MiniLM-L12-v2")
    log.info("✅ Embedder loaded — supports Bangla + English (384 dimensions)")


def embed_text(text: str) -> List[float]:
    if not _model:
        raise RuntimeError("Embedder not loaded. Call load_embedder() first.")
    return _model.encode(text, normalize_embeddings=True).tolist()


def embed_batch(texts: List[str]) -> List[List[float]]:
    if not _model:
        raise RuntimeError("Embedder not loaded. Call load_embedder() first.")
    return _model.encode(
        texts,
        normalize_embeddings=True,
        batch_size=32,
        show_progress_bar=True,
    ).tolist()
