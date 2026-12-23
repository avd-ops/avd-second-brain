"""Option 1B sentinel-verified read-only `qmd` bridge for C36 Tier 1 (spec 6.2 & 9.2).

Python 3.10+ standard library only.
Enforces:
  - `.privacy-mode` sentinel match before mounting any card tree.
  - Zero `raw-local` ancestor or descendant segments in `redacted` mode.
  - Zero symlinks/junctions/reparse points inside exported `cards/` or `assess_bundle_dir`.
  - `rerank=False` default on CPU, offline env vars forced on, bounded concurrency semaphore.
  - Killable subprocess timeout returning `OPERATION_TIMEOUT`.
  - Universal text sanitization (`NFKC`, strip `Cc`/`Cf`/`Co`/`Cs` & `U+E0000-E007F`) on every hit.

Personal project, not for production, as is; not affiliated with the author's employer,
Liquidware, ServiceNow or Microsoft.
"""
from __future__ import annotations

import json
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .security import (
    MAX_SNIPPET_BYTES,
    MAX_SNIPPET_CODE_POINTS,
    C36Error,
    assert_no_symlink_ancestors,
    check_sentinel,
    is_reparse_or_symlink,
    reject_unsafe_root_string,
    sanitize_text,
)
from .tier1_supply_chain import offline_subprocess_env

DEFAULT_DEADLINE_MS = 5000


def _assert_no_raw_local_segment(path: Path) -> None:
    parts = [p.casefold() for p in path.parts]
    if "raw-local" in parts:
        raise C36Error("NOT_FOUND", "raw-local path segment rejected in redacted qmd mount")


def _assert_clean_dir_tree(directory: Path, *, check_raw_local: bool) -> Path:
    safe_dir = reject_unsafe_root_string(directory)
    if check_raw_local:
        _assert_no_raw_local_segment(safe_dir)
    if is_reparse_or_symlink(safe_dir):
        raise C36Error("NOT_FOUND", "symlink/reparse directory rejected for qmd mount")
    if not safe_dir.is_dir():
        raise C36Error("NOT_FOUND", "qmd mount directory missing")
    assert_no_symlink_ancestors(safe_dir)
    for item in safe_dir.rglob("*"):
        if check_raw_local:
            _assert_no_raw_local_segment(item)
        if is_reparse_or_symlink(item):
            raise C36Error("NOT_FOUND", "symlink/reparse entry inside qmd mount rejected")
    return safe_dir.resolve()


def validate_qmd_mount(
    mode_root: Path,
    snapshot_id: str,
    *,
    assess_bundle_dir: Path | None = None,
    privacy_mode: str = "redacted",
) -> dict[str, Any]:
    """Validate sentinel-isolated, symlink-free directories allowed for a `qmd` collection."""
    root = reject_unsafe_root_string(mode_root)
    check_sentinel(root, privacy_mode)
    is_redacted = privacy_mode == "redacted"
    if is_redacted:
        _assert_no_raw_local_segment(root)
    cards_dir = _assert_clean_dir_tree(root / "snapshots" / snapshot_id / "cards", check_raw_local=is_redacted)
    assess_resolved: str | None = None
    if assess_bundle_dir is not None:
        assess_resolved = str(_assert_clean_dir_tree(Path(assess_bundle_dir), check_raw_local=is_redacted))
    return {
        "cardsDir": str(cards_dir),
        "assessDir": assess_resolved,
        "privacyMode": privacy_mode,
        "rerank": False,
        "offlineEnv": offline_subprocess_env(),
    }


class QmdBridge:
    """Bounded, read-only, sanitized `qmd` bridge with `rerank=False` CPU default."""

    def __init__(
        self,
        *,
        command: list[str] | None = None,
        runner: Callable[[str, dict[str, Any], int], list[dict[str, Any]]] | None = None,
        rerank: bool = False,
        max_workers: int = 1,
    ) -> None:
        self.command = list(command) if command else ["qmd"]
        self.runner = runner
        self.rerank = bool(rerank)
        self.semaphore = threading.BoundedSemaphore(max(1, int(max_workers)))

    def search(
        self,
        mode_root: Path,
        snapshot_id: str,
        query: str,
        scopes: list[str],
        *,
        assess_bundle_dir: Path | None = None,
        privacy_mode: str = "redacted",
        provenance_tiers: tuple[str, ...] = ("observed", "approved"),
        limit: int = 10,
        deadline_ms: int = DEFAULT_DEADLINE_MS,
    ) -> list[dict[str, Any]]:
        mount = validate_qmd_mount(
            mode_root,
            snapshot_id,
            assess_bundle_dir=assess_bundle_dir,
            privacy_mode=privacy_mode,
        )
        mount["rerank"] = self.rerank
        timeout_s = max(0.05, deadline_ms / 1000.0)
        if not self.semaphore.acquire(timeout=timeout_s):
            raise C36Error("OPERATION_TIMEOUT", "qmd bridge semaphore timeout")
        try:
            if self.runner is not None:
                raw_hits = self.runner(query, mount, limit)
            else:
                cmd = [
                    *self.command,
                    "search",
                    "--json",
                    "--limit",
                    str(int(limit)),
                    *(["--rerank"] if self.rerank else ["--no-rerank"]),
                    query,
                ]
                proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    env=mount["offlineEnv"],
                )
                try:
                    out_bytes, _ = proc.communicate(timeout=timeout_s)
                except subprocess.TimeoutExpired as exc:
                    proc.kill()
                    proc.communicate()
                    raise C36Error("OPERATION_TIMEOUT", "qmd subprocess killed on timeout") from exc
                if proc.returncode != 0:
                    raise C36Error("INCOMPATIBLE_SCHEMA_VERSION", "qmd subprocess failed")
                parsed = json.loads(out_bytes.decode("utf-8"))
                raw_hits = parsed.get("hits", []) if isinstance(parsed, dict) else parsed

            allowed_scopes = set(scopes)
            allowed_prov = set(provenance_tiers)
            hits: list[dict[str, Any]] = []
            for item in raw_hits or []:
                if not isinstance(item, dict):
                    continue
                scope = str(item.get("scope", "cards"))
                if scope not in allowed_scopes:
                    continue
                prov = str(item.get("provenance", "proposed"))
                if prov not in allowed_prov:
                    continue
                doc_id = sanitize_text(str(item.get("id", "")), 128, 128)
                if not doc_id:
                    continue
                raw_snippet = str(item.get("snippet", item.get("body", "")))
                clean_snippet = sanitize_text(raw_snippet, MAX_SNIPPET_CODE_POINTS, MAX_SNIPPET_BYTES)
                hits.append({
                    "id": doc_id,
                    "scope": scope,
                    "score": round(float(item.get("score", 0.0)), 4),
                    "provenanceTiers": [prov],
                    "snippetProvenance": prov,
                    "citation": f"{scope}:{doc_id}",
                    "snippet": clean_snippet,
                    "line": max(1, int(item.get("line", 1))),
                    "abstentionApplied": False,
                })
            hits.sort(key=lambda h: (-h["score"], h["scope"], h["id"]))
            return hits[:limit]
        finally:
            self.semaphore.release()
