"""Embedding generation with live API support and deterministic offline fallback."""
from __future__ import annotations

import hashlib
from collections.abc import Sequence

import litellm

from packages.db.config import get_settings


def deterministic_embed(text: str, dim: int = 384) -> list[float]:
    """Normalized bag-of-words + character-trigram hash projection matching seed_corpus."""
    vec = [0.0] * dim
    tokens = text.lower().split()
    for tok in tokens:
        h = int(hashlib.sha256(tok.encode("utf-8")).hexdigest(), 16)
        vec[h % dim] += 1.0
        for i in range(max(1, len(tok) - 2)):
            tri = tok[i : i + 3]
            th = int(hashlib.md5(tri.encode("utf-8")).hexdigest(), 16)
            vec[th % dim] += 0.5
    mag = sum(x * x for x in vec) ** 0.5
    if mag == 0:
        vec[0] = 1.0
        return vec
    return [x / mag for x in vec]


def embed_text(text: str) -> list[float]:
    settings = get_settings()
    if settings.litellm_mode != "mock" and settings.openai_api_key:
        try:
            resp = litellm.embedding(
                model=settings.embedding_model,
                input=[text],
                dimensions=settings.embedding_dim,
            )
            return list(resp.data[0]["embedding"])
        except Exception:
            pass
    return deterministic_embed(text, dim=settings.embedding_dim)


def embed_batch(texts: Sequence[str]) -> list[list[float]]:
    settings = get_settings()
    if settings.litellm_mode != "mock" and settings.openai_api_key and texts:
        try:
            resp = litellm.embedding(
                model=settings.embedding_model,
                input=list(texts),
                dimensions=settings.embedding_dim,
            )
            return [list(item["embedding"]) for item in resp.data]
        except Exception:
            pass
    return [deterministic_embed(t, dim=settings.embedding_dim) for t in texts]
