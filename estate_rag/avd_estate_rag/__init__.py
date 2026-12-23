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
from .tier1_hybrid import rrf_fuse
from .tier1_qmd import QmdBridge, validate_qmd_mount
from .tier1_supply_chain import (
    compute_embedding_config_sha256,
    offline_subprocess_env,
    verify_offline_artifact,
    verify_tier1_supply_chain,
)
from .tier1_vec import (
    SubprocessEmbedder,
    build_vec_sidecar,
    prune_vec_orphans,
    search_vec_sidecar,
)

__all__ = [
    "BuildInputs",
    "C36Error",
    "Pseudonymizer",
    "QmdBridge",
    "RefreshBudgets",
    "SubprocessEmbedder",
    "acquire_write_lock",
    "build_snapshot",
    "build_vec_sidecar",
    "check_index",
    "compute_embedding_config_sha256",
    "diff_snapshots",
    "emit_stderr_error",
    "ensure_mode_root",
    "explain_entity",
    "generate_card",
    "offline_subprocess_env",
    "prune_snapshots",
    "prune_vec_orphans",
    "query_estate",
    "refresh_snapshot",
    "render_host_pool_body",
    "render_snapshot_diff_body",
    "rrf_fuse",
    "run_preflight",
    "run_stdio_server",
    "sanitize_text",
    "search_knowledge",
    "search_vec_sidecar",
    "validate_entity_id",
    "validate_estate_id",
    "validate_qmd_mount",
    "validate_snapshot_id",
    "verify_offline_artifact",
    "verify_tier1_supply_chain",
]
