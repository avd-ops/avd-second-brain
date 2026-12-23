"""Deterministic Reciprocal Rank Fusion (RRF) for C36 Tier 1 hybrid retrieval.

Python 3.10+ standard library only.

Personal project, not for production, as is; not affiliated with the author's employer,
Liquidware, ServiceNow or Microsoft.
"""
from __future__ import annotations

from typing import Any

from .security import MAX_SNIPPET_BYTES, MAX_SNIPPET_CODE_POINTS, sanitize_text


def rrf_fuse(
    lexical_hits: list[dict[str, Any]],
    semantic_hits: list[dict[str, Any]],
    *,
    k: int = 60,
    lexical_weight: float = 1.2,
    semantic_weight: float = 1.0,
    limit: int = 10,
) -> list[dict[str, Any]]:
    """Fuse ranked lexical and semantic hit lists via weighted Reciprocal Rank Fusion."""
    merged: dict[tuple[str, str], dict[str, Any]] = {}
    scores: dict[tuple[str, str], float] = {}

    for rank, hit in enumerate(lexical_hits, start=1):
        key = (str(hit["scope"]), str(hit["id"]))
        entry = dict(hit)
        entry["snippet"] = sanitize_text(entry.get("snippet", ""), MAX_SNIPPET_CODE_POINTS, MAX_SNIPPET_BYTES)
        merged[key] = entry
        scores[key] = scores.get(key, 0.0) + (lexical_weight / (k + rank))

    for rank, hit in enumerate(semantic_hits, start=1):
        key = (str(hit["scope"]), str(hit["id"]))
        if key not in merged:
            entry = dict(hit)
            entry["snippet"] = sanitize_text(entry.get("snippet", ""), MAX_SNIPPET_CODE_POINTS, MAX_SNIPPET_BYTES)
            merged[key] = entry
        scores[key] = scores.get(key, 0.0) + (semantic_weight / (k + rank))

    fused: list[dict[str, Any]] = []
    for key, entry in merged.items():
        entry["score"] = round(scores[key], 6)
        entry["abstentionApplied"] = False
        fused.append(entry)

    fused.sort(key=lambda h: (-h["score"], h["scope"], h["id"]))
    return fused[:limit]
