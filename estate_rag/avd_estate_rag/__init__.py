"""AVD Estate RAG Tier 0 stdlib engine (foundation contract C36, Decision 0030).

Zero external runtime dependencies (Python 3.10+ stdlib only).

Personal project, not for production, as is; not affiliated with the author's employer,
Liquidware, ServiceNow or Microsoft.
"""
from __future__ import annotations

from .cards import generate_card, render_host_pool_body, render_snapshot_diff_body
from .indexer import BuildInputs, RefreshBudgets, build_snapshot, refresh_snapshot
from .mcp_server import run_stdio_server
from .query import (
    check_index,
    diff_snapshots,
    explain_entity,
    query_estate,
    search_knowledge,
)
from .security import (
    C36Error,
    Pseudonymizer,
    emit_stderr_error,
    sanitize_text,
    validate_entity_id,
    validate_estate_id,
    validate_snapshot_id,
)
from .storage import (
    acquire_write_lock,
    ensure_mode_root,
    prune_snapshots,
    run_preflight,
)

__all__ = [
    "BuildInputs",
    "C36Error",
    "Pseudonymizer",
    "RefreshBudgets",
    "acquire_write_lock",
    "build_snapshot",
    "check_index",
    "diff_snapshots",
    "emit_stderr_error",
    "ensure_mode_root",
    "explain_entity",
    "generate_card",
    "prune_snapshots",
    "query_estate",
    "refresh_snapshot",
    "render_host_pool_body",
    "render_snapshot_diff_body",
    "run_preflight",
    "run_stdio_server",
    "sanitize_text",
    "search_knowledge",
    "validate_entity_id",
    "validate_estate_id",
    "validate_snapshot_id",
]
