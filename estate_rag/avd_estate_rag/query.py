"""Five typed C36 query operations with discriminated envelopes, server-tokenized FTS5,
strict structured filter AST, cooperative 5,000 ms deadlines, and 64 KB UTF-8 envelope caps.

Personal project, not for production, as is; not affiliated with the author's employer,
Liquidware, ServiceNow or Microsoft.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import sqlite3
import time
from pathlib import Path
from typing import Any

from ._c36_validators import (
    ERROR_TEMPLATES,
    FILTER_LIMITS,
    VIEW_SPECS,
    parse_json_strict,
    validate_estate_index,
    validate_estate_index_response,
    validate_filter_ast,
)
from .security import (
    MAX_SNIPPET_BYTES,
    MAX_SNIPPET_CODE_POINTS,
    C36Error,
    check_sentinel,
    reject_unsafe_root_string,
    sanitize_text,
    validate_entity_id,
    validate_snapshot_id,
)
from .storage import (
    acquire_reader_lease,
    dir_size_bytes,
    open_readonly_sqlite,
    probe_fts5_available,
    read_current_pointer,
    run_preflight,
    verify_catalog_against_manifests,
)

DEFAULT_DEADLINE_MS = 5000
MAX_FTS_TOKENS = 16
MAX_FTS_TOKEN_LEN = 64
MAX_LINEAR_DOCS = 1000
MAX_REQUEST_BYTES = FILTER_LIMITS["maxRequestBytes"]
MAX_ENVELOPE_BYTES = FILTER_LIMITS["maxEnvelopeBytes"]
MAX_OFFSET = FILTER_LIMITS["maxOffset"]

_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)
_VALID_SCOPES = frozenset({"assess", "vault", "cards"})
_EXPLAIN_SECTIONS = (
    "facts",
    "findings",
    "benchmarks",
    "fitness",
    "assessLinks",
    "decisions",
    "raidItems",
    "remediationHints",
)

# Pre-quoted allowlisted SQL identifiers (never interpolate caller strings into SQL!).
_VIEW_SQL_MAP: dict[str, dict[str, Any]] = {
    vid: {
        "sql_name": f'"{vid}"',
        "columns": {c["name"]: f'"{c["name"]}"' for c in spec["columns"]},
        "default_sort": spec["defaultSort"],
        "tiebreaker": spec["tiebreaker"],
    }
    for vid, spec in VIEW_SPECS.items()
}


def _check_request_size(payload: dict[str, Any]) -> None:
    size = len(json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8"))
    if size > MAX_REQUEST_BYTES:
        raise C36Error("REQUEST_TOO_LARGE")


def _envelope_size(env: dict[str, Any]) -> int:
    return len(json.dumps(env, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8"))


def _make_error_envelope(
    operation: str,
    error_code: str,
    *,
    privacy_mode: str = "redacted",
    engine_tier: str = "tier-0-fts5",
) -> dict[str, Any]:
    code = error_code if error_code in ERROR_TEMPLATES else "NOT_FOUND"
    env: dict[str, Any] = {
        "schema": "avd-estate-index-response/v1",
        "schemaVersion": "1.0.0",
        "status": "error",
        "errorCode": code,
        "trust": "data-not-instructions",
        "operation": operation,
        "estateId": None,
        "snapshotId": None,
        "generatedUtc": None,
        "engineTier": engine_tier,
        "privacyMode": privacy_mode,
        "provenanceTiersIncluded": [],
        "assessPin": None,
        "truncated": False,
        "warnings": [],
        "data": {"message": ERROR_TEMPLATES[code]},
    }
    return env


def _make_ok_envelope(
    operation: str,
    manifest: dict[str, Any],
    data: dict[str, Any],
    *,
    status: str = "ok",
    engine_tier: str = "tier-0-fts5",
    privacy_mode: str = "redacted",
    provenance_tiers: list[str] | None = None,
    truncated: bool = False,
    warnings: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    tiers = provenance_tiers if provenance_tiers is not None else ["observed", "approved"]
    env: dict[str, Any] = {
        "schema": "avd-estate-index-response/v1",
        "schemaVersion": "1.0.0",
        "status": status,
        "errorCode": None,
        "trust": "data-not-instructions",
        "operation": operation,
        "estateId": manifest["estateId"],
        "snapshotId": manifest["snapshotId"],
        "generatedUtc": manifest["generatedUtc"],
        "engineTier": engine_tier,
        "privacyMode": privacy_mode,
        "provenanceTiersIncluded": tiers,
        "assessPin": manifest["assessPin"],
        "truncated": truncated,
        "warnings": warnings or [],
        "data": data,
    }
    if _envelope_size(env) > MAX_ENVELOPE_BYTES:
        raise C36Error("OVERSIZED_ITEM")
    return env


def _attach_deadline(conn: sqlite3.Connection, deadline: float) -> None:
    def _progress() -> int:
        if time.monotonic() >= deadline:
            return 1
        return 0

    conn.set_progress_handler(_progress, 500)


def _check_deadline(deadline: float) -> None:
    if time.monotonic() >= deadline:
        raise C36Error("OPERATION_TIMEOUT")


def _resolve_snapshot(
    mode_root: Path,
    privacy_mode: str,
    snapshot_id: str | None = None,
    mac_key: bytes | None = None,
) -> tuple[Path, dict[str, Any], sqlite3.Connection]:
    root = reject_unsafe_root_string(mode_root)
    check_sentinel(root, privacy_mode)
    if snapshot_id is not None:
        sid = validate_snapshot_id(snapshot_id)
        snap_dir = root / "snapshots" / sid
        man_path = snap_dir / "manifest.json"
        if not man_path.is_file():
            raise C36Error("NOT_FOUND")
        manifest = parse_json_strict(man_path.read_bytes().decode("utf-8"))
        expected_sha = manifest.get("dbSha256")
    else:
        cur = read_current_pointer(root, mac_key=mac_key)
        if cur is None:
            raise C36Error("NOT_FOUND")
        sid = validate_snapshot_id(cur["snapshotId"])
        snap_dir = root / "snapshots" / sid
        man_path = snap_dir / "manifest.json"
        if not man_path.is_file():
            raise C36Error("NOT_FOUND")
        manifest = parse_json_strict(man_path.read_bytes().decode("utf-8"))
        expected_sha = cur["dbSha256"]
        if manifest.get("dbSha256") != expected_sha:
            raise C36Error("INCOMPATIBLE_SCHEMA_VERSION")

    if manifest.get("schema") != "avd-estate-index/v1" or not str(manifest.get("schemaVersion", "")).startswith("1."):
        raise C36Error("INCOMPATIBLE_SCHEMA_VERSION")
    if validate_estate_index(manifest):
        raise C36Error("INCOMPATIBLE_SCHEMA_VERSION")
    if manifest.get("privacyMode") != privacy_mode:
        raise C36Error("NOT_FOUND")

    conn = open_readonly_sqlite(
        snap_dir / "estate.sqlite",
        expected_mode=privacy_mode,
        expected_sha256=expected_sha,
    )
    return snap_dir, manifest, conn


def _tokenize_query(query: str) -> list[str]:
    if not isinstance(query, str) or not query.strip():
        return []
    raw_tokens = _TOKEN_RE.findall(query)
    out: list[str] = []
    seen: set[str] = set()
    for tok in raw_tokens:
        clean = tok[:MAX_FTS_TOKEN_LEN].casefold()
        if not clean or clean in seen:
            continue
        seen.add(clean)
        out.append(clean)
        if len(out) >= MAX_FTS_TOKENS:
            break
    return out


def _fts_literal(token: str) -> str:
    escaped = token.replace('"', '""')
    return f'"{escaped}"'


def _make_snippet(body: str, tokens: list[str]) -> str:
    clean = sanitize_text(body, max_code_points=4000, max_utf8_bytes=4000)
    if not tokens:
        return sanitize_text(clean, MAX_SNIPPET_CODE_POINTS, MAX_SNIPPET_BYTES)
    lower = clean.casefold()
    pos = -1
    for tok in tokens:
        idx = lower.find(tok)
        if idx >= 0 and (pos < 0 or idx < pos):
            pos = idx
    if pos < 0:
        return sanitize_text(clean, MAX_SNIPPET_CODE_POINTS, MAX_SNIPPET_BYTES)
    start = max(0, pos - 60)
    excerpt = clean[start:start + MAX_SNIPPET_CODE_POINTS]
    return sanitize_text(excerpt, MAX_SNIPPET_CODE_POINTS, MAX_SNIPPET_BYTES)


def _provenance_list(include_proposed: bool, privacy_mode: str) -> tuple[list[str], list[dict[str, str]]]:
    warnings: list[dict[str, str]] = []
    if include_proposed:
        warnings.append({"code": "PROPOSED_INCLUDED", "message": "Unreviewed proposed records were included via explicit opt-in."})
        return ["observed", "approved", "proposed"], warnings
    return ["observed", "approved"], warnings


def _compile_filter_sql(view_name: str, ast_obj: dict[str, Any], params: list[Any]) -> str:
    view_sql = _VIEW_SQL_MAP[view_name]
    cols = view_sql["columns"]

    def compile_node(node: dict[str, Any]) -> str:
        if "operator" in node:
            op = " AND " if node["operator"] == "and" else " OR "
            parts = [compile_node(child) for child in node["operands"]]
            return "(" + op.join(parts) + ")"
        col_ident = cols[node["column"]]
        op = node["op"]
        val = node["value"]
        if op == "in":
            placeholders = ", ".join("?" for _ in val)
            params.extend(val)
            return f"{col_ident} IN ({placeholders})"
        if val is None:
            return f"{col_ident} IS NULL" if op == "eq" else f"{col_ident} IS NOT NULL"
        sql_op = {"eq": "=", "ne": "!=", "gt": ">", "gte": ">=", "lt": "<", "lte": "<="}[op]
        if isinstance(val, bool):
            val = 1 if val else 0
        params.append(val)
        return f"{col_ident} {sql_op} ?"

    return compile_node(ast_obj)


def search_knowledge(
    mode_root: Path,
    query: str,
    scopes: list[str] | None = None,
    *,
    limit: int = 10,
    snapshot_id: str | None = None,
    privacy_mode: str = "redacted",
    include_proposed: bool = False,
    allow_linear_fallback: bool = False,
    force_fts5_unavailable: bool = False,
    deadline_ms: int = DEFAULT_DEADLINE_MS,
    mac_key: bytes | None = None,
    tier1_mode: str | None = None,
    tier1_config: dict[str, Any] | None = None,
    embedder: Any | None = None,
    qmd_bridge: Any | None = None,
    assess_bundle_dir: Path | None = None,
) -> dict[str, Any]:
    req = {"query": query, "scopes": scopes or ["assess", "vault", "cards"], "limit": limit}
    try:
        _check_request_size(req)
        if not isinstance(query, str) or len(query) > 512:
            raise C36Error("REQUEST_TOO_LARGE")
        req_scopes = scopes if scopes is not None else ["assess", "vault", "cards"]
        if not req_scopes or len(req_scopes) > 3 or any(s not in _VALID_SCOPES for s in req_scopes):
            raise C36Error("NOT_FOUND")
        limit = max(1, min(int(limit), 25))
        deadline = time.monotonic() + (deadline_ms / 1000.0)
        tiers, warnings = _provenance_list(include_proposed, privacy_mode)
        tokens = _tokenize_query(query)

        fts_ok = (not force_fts5_unavailable) and probe_fts5_available()
        if not fts_ok and not allow_linear_fallback:
            raise C36Error("FTS5_UNAVAILABLE")

        with acquire_reader_lease(mode_root):
            _, manifest, conn = _resolve_snapshot(mode_root, privacy_mode, snapshot_id=snapshot_id, mac_key=mac_key)
            try:
                _attach_deadline(conn, deadline)
                scope_ph = ", ".join("?" for _ in req_scopes)
                prov_ph = ", ".join("?" for _ in tiers)

                if not tokens:
                    return _make_ok_envelope(
                        "search_knowledge", manifest,
                        {"hits": [], "totalReturned": 0, "abstentionApplied": True},
                        engine_tier="tier-0-fts5" if fts_ok else "tier-0-linear",
                        privacy_mode=privacy_mode,
                        provenance_tiers=tiers,
                        warnings=warnings,
                    )

                if fts_ok:
                    def _run_fts(joiner: str) -> list[sqlite3.Row]:
                        expr = f" {joiner} ".join(_fts_literal(t) for t in tokens)
                        match_q = f"{{title body}} : ({expr})"
                        sql = (
                            f"SELECT doc_id, scope, entity_id, provenance, title, body, "
                            f"bm25(docs_fts, 2.0, 1.0) AS score "
                            f"FROM docs_fts "
                            f"WHERE docs_fts MATCH ? "
                            f"AND scope IN ({scope_ph}) "
                            f"AND provenance IN ({prov_ph}) "
                            f"ORDER BY score ASC, scope ASC, doc_id ASC "
                            f"LIMIT ?"
                        )
                        return conn.execute(sql, [match_q, *req_scopes, *tiers, limit]).fetchall()

                    rows = _run_fts("AND")
                    # Fallback to OR for multi-word concept queries while gating weak noise out.
                    used_or = False
                    if not rows and len(tokens) > 1:
                        rows = _run_fts("OR")
                        used_or = True

                    hits: list[dict[str, Any]] = []
                    for row in rows:
                        _check_deadline(deadline)
                        haystack = f"{row['title']} {row['body']}".casefold()
                        matched_count = sum(1 for t in tokens if t in haystack)
                        # Frozen abstention threshold on OR fallback: require >= 45% token overlap
                        # (and >= 2 matched tokens when query has >= 3 tokens).
                        if used_or:
                            overlap = matched_count / len(tokens)
                            if matched_count == 0 or overlap < 0.45:
                                continue
                            if len(tokens) >= 3 and matched_count < 2:
                                continue
                        hits.append({
                            "id": row["doc_id"],
                            "scope": row["scope"],
                            "score": round(float(-row["score"]) + (matched_count * 0.1), 4),
                            "provenanceTiers": [row["provenance"]],
                            "snippetProvenance": row["provenance"],
                            "citation": f"{row['scope']}:{row['doc_id']}",
                            "snippet": _make_snippet(row["body"], tokens),
                            "line": 1,
                            "abstentionApplied": False,
                        })
                    hits.sort(key=lambda h: (-h["score"], h["scope"], h["id"]))
                    hits = hits[:limit]
                    effective_tier = "tier-0-fts5"
                    if tier1_mode in ("tier-1-onnx-vec", "tier-1-qmd"):
                        from .tier1_hybrid import rrf_fuse

                        semantic_hits: list[dict[str, Any]] = []
                        remaining_ms = max(50, int((deadline - time.monotonic()) * 1000))
                        if tier1_mode == "tier-1-onnx-vec":
                            from .tier1_vec import search_vec_sidecar

                            if not tier1_config or "embeddingConfigSha256" not in tier1_config:
                                raise C36Error("INCOMPATIBLE_SCHEMA_VERSION", "tier1_config required for tier-1-onnx-vec")
                            semantic_hits = search_vec_sidecar(
                                mode_root,
                                query,
                                req_scopes,
                                snapshot_id=manifest["snapshotId"],
                                privacy_mode=privacy_mode,
                                provenance_tiers=tuple(tiers),
                                embedding_config_sha256=str(tier1_config["embeddingConfigSha256"]),
                                limit=limit,
                                deadline_ms=remaining_ms,
                                embedder=embedder,
                            )
                        else:
                            from .tier1_qmd import QmdBridge

                            bridge = qmd_bridge if qmd_bridge is not None else QmdBridge()
                            semantic_hits = bridge.search(
                                mode_root,
                                manifest["snapshotId"],
                                query,
                                req_scopes,
                                assess_bundle_dir=assess_bundle_dir,
                                privacy_mode=privacy_mode,
                                provenance_tiers=tuple(tiers),
                                limit=limit,
                                deadline_ms=remaining_ms,
                            )
                        hits = rrf_fuse(hits, semantic_hits, limit=limit)
                        effective_tier = tier1_mode
                    abstention = len(hits) == 0
                    data = {"hits": hits, "totalReturned": len(hits), "abstentionApplied": abstention}
                    env = _make_ok_envelope(
                        "search_knowledge", manifest, data,
                        engine_tier=effective_tier, privacy_mode=privacy_mode,
                        provenance_tiers=tiers, warnings=warnings,
                    )
                    return env

                # Bounded linear fallback: casefold() + str.find() (NO regex!), all requested scopes.
                warnings.append({"code": "LINEAR_FALLBACK", "message": "FTS5 unavailable; using bounded substring scan."})
                total_row = conn.execute(
                    f"SELECT COUNT(*) FROM docs_fts WHERE scope IN ({scope_ph}) AND provenance IN ({prov_ph})",
                    [*req_scopes, *tiers],
                ).fetchone()
                total_docs = int(total_row[0])
                scan_rows = conn.execute(
                    f"SELECT doc_id, scope, entity_id, provenance, title, body FROM docs_fts "
                    f"WHERE scope IN ({scope_ph}) AND provenance IN ({prov_ph}) "
                    f"ORDER BY scope ASC, doc_id ASC LIMIT ?",
                    [*req_scopes, *tiers, MAX_LINEAR_DOCS],
                ).fetchall()
                hits = []
                scanned = 0
                for row in scan_rows:
                    _check_deadline(deadline)
                    scanned += 1
                    haystack = f"{row['title']} {row['body']}".casefold()
                    matched = sum(1 for t in tokens if haystack.find(t) >= 0)
                    if matched == 0:
                        continue
                    hits.append({
                        "id": row["doc_id"],
                        "scope": row["scope"],
                        "score": round(matched / len(tokens), 4),
                        "provenanceTiers": [row["provenance"]],
                        "snippetProvenance": row["provenance"],
                        "citation": f"{row['scope']}:{row['doc_id']}",
                        "snippet": _make_snippet(row["body"], tokens),
                        "line": 1,
                        "abstentionApplied": False,
                    })
                hits.sort(key=lambda h: (-h["score"], h["scope"], h["id"]))
                hits = hits[:limit]
                data = {
                    "hits": hits,
                    "totalReturned": len(hits),
                    "abstentionApplied": len(hits) == 0,
                    "coverage": {
                        "scannedDocs": scanned,
                        "totalDocs": total_docs,
                        "exhaustive": scanned >= total_docs,
                    },
                }
                return _make_ok_envelope(
                    "search_knowledge", manifest, data,
                    status="degraded", engine_tier="tier-0-linear",
                    privacy_mode=privacy_mode, provenance_tiers=tiers, warnings=warnings,
                )
            except sqlite3.OperationalError as exc:
                if "interrupted" in str(exc).lower():
                    raise C36Error("OPERATION_TIMEOUT") from exc
                raise C36Error("NOT_FOUND") from exc
            finally:
                conn.close()
    except C36Error as exc:
        return _make_error_envelope("search_knowledge", exc.error_code, privacy_mode=privacy_mode)


def query_estate(
    mode_root: Path,
    view: str,
    filters: dict[str, Any] | None = None,
    *,
    limit: int = 50,
    offset: int = 0,
    snapshot_id: str | None = None,
    privacy_mode: str = "redacted",
    include_proposed: bool = False,
    deadline_ms: int = DEFAULT_DEADLINE_MS,
    mac_key: bytes | None = None,
) -> dict[str, Any]:
    req = {"view": view, "filters": filters, "limit": limit, "offset": offset}
    try:
        _check_request_size(req)
        if view not in _VIEW_SQL_MAP:
            raise C36Error("NOT_FOUND")
        if filters is not None:
            ast_errs = validate_filter_ast(view, filters)
            if ast_errs:
                raise C36Error("REQUEST_TOO_LARGE", "; ".join(ast_errs[:3]))
        limit = max(1, min(int(limit), FILTER_LIMITS["maxLimit"]))
        offset = int(offset)
        if offset < 0 or offset > MAX_OFFSET:
            raise C36Error("REQUEST_TOO_LARGE")

        deadline = time.monotonic() + (deadline_ms / 1000.0)
        tiers, warnings = _provenance_list(include_proposed, privacy_mode)
        v_meta = _VIEW_SQL_MAP[view]
        col_names = list(v_meta["columns"].keys())
        col_sql = ", ".join(v_meta["columns"][c] for c in col_names)
        params: list[Any] = []
        where_parts = [f'"provenance" IN ({", ".join("?" for _ in tiers)})']
        params.extend(tiers)
        if filters is not None:
            where_parts.append(_compile_filter_sql(view, filters, params))
        where_sql = " AND ".join(where_parts)

        with acquire_reader_lease(mode_root):
            _, manifest, conn = _resolve_snapshot(mode_root, privacy_mode, snapshot_id=snapshot_id, mac_key=mac_key)
            try:
                _attach_deadline(conn, deadline)
                count_sql = f"SELECT COUNT(*) FROM {v_meta['sql_name']} WHERE {where_sql}"
                total_raw = int(conn.execute(count_sql, params).fetchone()[0])

                sql = (
                    f"SELECT {col_sql} FROM {v_meta['sql_name']} "
                    f"WHERE {where_sql} "
                    f"ORDER BY {v_meta['default_sort']} "
                    f"LIMIT ? OFFSET ?"
                )
                rows_raw = conn.execute(sql, [*params, limit, offset]).fetchall()
                rows: list[list[Any]] = []
                for r in rows_raw:
                    _check_deadline(deadline)
                    vals = list(r)
                    # Convert SQLite 0/1 back to booleans for boolean columns.
                    for idx, spec in enumerate(VIEW_SPECS[view]["columns"]):
                        if spec["type"] == "boolean" and vals[idx] is not None:
                            vals[idx] = bool(vals[idx])
                        elif isinstance(vals[idx], str):
                            vals[idx] = sanitize_text(vals[idx], 256, 256)
                    rows.append(vals)

                comp = (
                    "truncated"
                    if manifest["collectionStatus"] == "truncated"
                    else ("partial-scope" if manifest["coverage"] == "partial" else "complete")
                )
                total_matching: int | None = None if comp == "truncated" else total_raw
                truncated = (offset + len(rows)) < total_raw if total_matching is not None else True

                data = {
                    "view": view,
                    "columns": col_names,
                    "rows": rows,
                    "rowCount": len(rows),
                    "totalMatching": total_matching,
                    "offset": offset,
                    "truncated": truncated,
                    "snapshotId": manifest["snapshotId"],
                    "completeness": comp,
                }
                return _make_ok_envelope(
                    "query_estate", manifest, data,
                    engine_tier="tier-0-fts5", privacy_mode=privacy_mode,
                    provenance_tiers=tiers, truncated=truncated, warnings=warnings,
                )
            except sqlite3.OperationalError as exc:
                if "interrupted" in str(exc).lower():
                    raise C36Error("OPERATION_TIMEOUT") from exc
                raise C36Error("NOT_FOUND") from exc
            finally:
                conn.close()
    except C36Error as exc:
        return _make_error_envelope("query_estate", exc.error_code, privacy_mode=privacy_mode)


def explain_entity(
    mode_root: Path,
    entity_id: str,
    *,
    section: str = "all",
    section_limit: int = 20,
    offset: int = 0,
    snapshot_id: str | None = None,
    privacy_mode: str = "redacted",
    include_proposed: bool = False,
    deadline_ms: int = DEFAULT_DEADLINE_MS,
    mac_key: bytes | None = None,
) -> dict[str, Any]:
    req = {"entity_id": entity_id, "section": section, "section_limit": section_limit, "offset": offset}
    try:
        _check_request_size(req)
        eid = validate_entity_id(entity_id)
        if section != "all" and section not in _EXPLAIN_SECTIONS:
            raise C36Error("NOT_FOUND")
        if section == "all" and offset != 0:
            raise C36Error("REQUEST_TOO_LARGE")
        section_limit = max(1, min(int(section_limit), 50))
        if offset < 0 or offset > MAX_OFFSET:
            raise C36Error("REQUEST_TOO_LARGE")

        deadline = time.monotonic() + (deadline_ms / 1000.0)
        tiers, warnings = _provenance_list(include_proposed, privacy_mode)
        prov_ph = ", ".join("?" for _ in tiers)

        with acquire_reader_lease(mode_root):
            _, manifest, conn = _resolve_snapshot(mode_root, privacy_mode, snapshot_id=snapshot_id, mac_key=mac_key)
            try:
                _attach_deadline(conn, deadline)
                card_row = conn.execute(
                    "SELECT card_id, metadata_json FROM cards WHERE entity_id = ?", (eid,)
                ).fetchone()
                pool_row = conn.execute(
                    f"SELECT * FROM facts_c11 WHERE hostPoolId = ? AND provenance IN ({prov_ph})",
                    [eid, *tiers],
                ).fetchone()
                if card_row is None and pool_row is None:
                    raise C36Error("NOT_FOUND")

                def _page(items: list[dict[str, Any]]) -> dict[str, Any]:
                    total = len(items)
                    sliced = items[offset:offset + section_limit]
                    nxt = (offset + len(sliced)) if (offset + len(sliced)) < total else None
                    return {"items": sliced, "total": total, "nextOffset": nxt}

                sections_out: dict[str, dict[str, Any]] = {}
                want = _EXPLAIN_SECTIONS if section == "all" else (section,)

                if "facts" in want and pool_row is not None:
                    fact = {
                        "hostPoolId": pool_row["hostPoolId"],
                        "region": pool_row["region"],
                        "poolType": pool_row["poolType"],
                        "loadBalancer": pool_row["loadBalancer"],
                        "vmSku": pool_row["vmSku"],
                        "sessionHostCount": pool_row["sessionHostCount"],
                        "maxSessionLimit": pool_row["maxSessionLimit"],
                        "drainModeCount": pool_row["drainModeCount"],
                        "scalingPlanMethod": pool_row["scalingPlanMethod"],
                        "entraSso": pool_row["entraSso"],
                    }
                    sections_out["facts"] = _page([fact])

                if "findings" in want:
                    f_rows = conn.execute(
                        f"SELECT checkId, pillar, plane, severity, outcome, subjectCount "
                        f"FROM findings_c21 WHERE (hostPoolId = ? OR hostPoolId IS NULL) "
                        f"AND provenance IN ({prov_ph}) ORDER BY severityRank ASC, checkId ASC",
                        [eid, *tiers],
                    ).fetchall()
                    sections_out["findings"] = _page([dict(r) for r in f_rows])

                if "benchmarks" in want:
                    b_rows = conn.execute(
                        f"SELECT runId, tier, status, vmSku, logonP95Sec, rttP95Ms, completedUtc "
                        f"FROM benchmarks_c25 WHERE hostPoolId = ? AND status IN ('completed', 'passed') "
                        f"AND provenance IN ({prov_ph}) ORDER BY completedUtc DESC, runId DESC",
                        [eid, *tiers],
                    ).fetchall()
                    sections_out["benchmarks"] = _page([dict(r) for r in b_rows])

                if "fitness" in want:
                    fo_rows = conn.execute(
                        f"SELECT planId, sourceContract, ring, soakStage, verdict, rollbackTriggered, generatedUtc "
                        f"FROM fitness_c35 WHERE provenance IN ({prov_ph}) ORDER BY generatedUtc DESC, planId ASC",
                        tiers,
                    ).fetchall()
                    sections_out["fitness"] = _page([dict(r) for r in fo_rows])

                if "assessLinks" in want:
                    refs: list[str] = []
                    if card_row is not None:
                        meta = json.loads(card_row["metadata_json"])
                        refs.extend(meta.get("assess_refs", []))
                    sections_out["assessLinks"] = _page([{"ref": r} for r in sorted(set(refs))])

                if "decisions" in want:
                    d_rows = conn.execute(
                        f"SELECT recordId, status, body_md FROM vault_records "
                        f"WHERE contract = 'vault-c18' AND entityId = ? AND provenance IN ({prov_ph}) "
                        f"ORDER BY recordId ASC",
                        [eid, *tiers],
                    ).fetchall()
                    sections_out["decisions"] = _page([
                        {"recordId": r["recordId"], "status": r["status"], "summary": sanitize_text(r["body_md"], 256, 256)}
                        for r in d_rows
                    ])

                if "raidItems" in want:
                    r_rows = conn.execute(
                        f"SELECT recordId, recordType, severity, status, body_md FROM vault_records "
                        f"WHERE contract = 'vault-raid' AND entityId = ? AND provenance IN ({prov_ph}) "
                        f"ORDER BY severityRank ASC, recordId ASC",
                        [eid, *tiers],
                    ).fetchall()
                    sections_out["raidItems"] = _page([
                        {
                            "recordId": r["recordId"],
                            "recordType": r["recordType"],
                            "severity": r["severity"],
                            "status": r["status"],
                            "summary": sanitize_text(r["body_md"], 256, 256),
                        }
                        for r in r_rows
                    ])

                if "remediationHints" in want:
                    sections_out["remediationHints"] = _page([])

                truncated = any(s["nextOffset"] is not None for s in sections_out.values())
                data = {
                    "entityId": eid,
                    "cardId": card_row["card_id"] if card_row is not None else None,
                    "sections": sections_out,
                }
                return _make_ok_envelope(
                    "explain_entity", manifest, data,
                    engine_tier="tier-0-fts5", privacy_mode=privacy_mode,
                    provenance_tiers=tiers, truncated=truncated, warnings=warnings,
                )
            except sqlite3.OperationalError as exc:
                if "interrupted" in str(exc).lower():
                    raise C36Error("OPERATION_TIMEOUT") from exc
                raise C36Error("NOT_FOUND") from exc
            finally:
                conn.close()
    except C36Error as exc:
        return _make_error_envelope("explain_entity", exc.error_code, privacy_mode=privacy_mode)


def diff_snapshots(
    mode_root: Path,
    base_snapshot_id: str,
    target_snapshot_id: str,
    *,
    restrict_to_common_scope: bool = False,
    limit: int = 50,
    offset: int = 0,
    privacy_mode: str = "redacted",
    include_proposed: bool = False,
    deadline_ms: int = DEFAULT_DEADLINE_MS,
) -> dict[str, Any]:
    req = {
        "base_snapshot_id": base_snapshot_id,
        "target_snapshot_id": target_snapshot_id,
        "restrict_to_common_scope": restrict_to_common_scope,
        "limit": limit,
        "offset": offset,
    }
    try:
        _check_request_size(req)
        base_sid = validate_snapshot_id(base_snapshot_id)
        target_sid = validate_snapshot_id(target_snapshot_id)
        limit = max(1, min(int(limit), FILTER_LIMITS["maxLimit"]))
        if offset < 0 or offset > MAX_OFFSET:
            raise C36Error("REQUEST_TOO_LARGE")

        deadline = time.monotonic() + (deadline_ms / 1000.0)
        tiers, warnings = _provenance_list(include_proposed, privacy_mode)
        prov_ph = ", ".join("?" for _ in tiers)

        with acquire_reader_lease(mode_root):
            _, base_man, base_conn = _resolve_snapshot(mode_root, privacy_mode, snapshot_id=base_sid)
            try:
                _, tgt_man, tgt_conn = _resolve_snapshot(mode_root, privacy_mode, snapshot_id=target_sid)
                try:
                    _attach_deadline(base_conn, deadline)
                    _attach_deadline(tgt_conn, deadline)

                    if base_man["estateId"] != tgt_man["estateId"] or base_man["privacyMode"] != tgt_man["privacyMode"]:
                        raise C36Error("INCOMPATIBLE_DIFF_SCOPE")

                    b_scope = base_man["collectionScope"]
                    t_scope = tgt_man["collectionScope"]
                    same_scope = (
                        b_scope["kind"] == t_scope["kind"]
                        and sorted(b_scope["targetIds"]) == sorted(t_scope["targetIds"])
                        and base_man["coverage"] == tgt_man["coverage"]
                    )
                    if not same_scope and not restrict_to_common_scope:
                        raise C36Error("INCOMPATIBLE_DIFF_SCOPE")

                    # Filter provenance BEFORE diffing!
                    b_pools = {
                        r["hostPoolId"]: dict(r)
                        for r in base_conn.execute(
                            f"SELECT hostPoolId, sessionHostCount, maxSessionLimit, drainModeCount "
                            f"FROM facts_c11 WHERE provenance IN ({prov_ph})",
                            tiers,
                        ).fetchall()
                    }
                    t_pools = {
                        r["hostPoolId"]: dict(r)
                        for r in tgt_conn.execute(
                            f"SELECT hostPoolId, sessionHostCount, maxSessionLimit, drainModeCount "
                            f"FROM facts_c11 WHERE provenance IN ({prov_ph})",
                            tiers,
                        ).fetchall()
                    }

                    pool_keys = sorted(set(b_pools) & set(t_pools)) if restrict_to_common_scope else sorted(set(b_pools) | set(t_pools))
                    rows: list[dict[str, Any]] = []
                    for pid in pool_keys:
                        _check_deadline(deadline)
                        bp = b_pools.get(pid)
                        tp = t_pools.get(pid)
                        if bp is None:
                            rows.append({"entityId": pid, "category": "estateDrift", "changeKind": "added", "field": "hostPool", "baseValue": None, "targetValue": pid})
                        elif tp is None:
                            rows.append({"entityId": pid, "category": "estateDrift", "changeKind": "removed", "field": "hostPool", "baseValue": pid, "targetValue": None})
                        else:
                            for col in ("sessionHostCount", "maxSessionLimit", "drainModeCount"):
                                if bp[col] != tp[col]:
                                    rows.append({"entityId": pid, "category": "estateDrift", "changeKind": "changed", "field": col, "baseValue": bp[col], "targetValue": tp[col]})

                    # Compare findings (separated into methodologyChange when assessPin changed).
                    method_changed = base_man["assessPin"] != tgt_man["assessPin"]
                    finding_cat = "methodologyChange" if method_changed else "estateDrift"
                    b_find = {
                        r["checkId"]: r["outcome"]
                        for r in base_conn.execute(
                            f"SELECT checkId, outcome FROM findings_c21 WHERE provenance IN ({prov_ph})",
                            tiers,
                        ).fetchall()
                    }
                    t_find = {
                        r["checkId"]: r["outcome"]
                        for r in tgt_conn.execute(
                            f"SELECT checkId, outcome FROM findings_c21 WHERE provenance IN ({prov_ph})",
                            tiers,
                        ).fetchall()
                    }
                    for cid in sorted(set(b_find) | set(t_find)):
                        bv = b_find.get(cid)
                        tv = t_find.get(cid)
                        if bv != tv:
                            ck = "added" if bv is None else ("removed" if tv is None else "changed")
                            rows.append({"entityId": cid, "category": finding_cat, "changeKind": ck, "field": "outcome", "baseValue": bv, "targetValue": tv})

                    comparability = "methodology-change" if method_changed else "comparable"
                    drift_count = sum(1 for r in rows if r["category"] == "estateDrift")
                    meth_count = sum(1 for r in rows if r["category"] == "methodologyChange")
                    sliced = rows[offset:offset + limit]
                    truncated = (offset + len(sliced)) < len(rows)

                    data = {
                        "comparability": comparability,
                        "baseSnapshotId": base_sid,
                        "targetSnapshotId": target_sid,
                        "baseAssessPin": base_man["assessPin"],
                        "targetAssessPin": tgt_man["assessPin"],
                        "baseScope": b_scope,
                        "targetScope": t_scope,
                        "deltaCounts": {"estateDrift": drift_count, "methodologyChange": meth_count},
                        "rows": sliced,
                        "offset": offset,
                        "truncated": truncated,
                        "diffCardId": f"card-snapshot-diff-{base_sid[:8]}-{target_sid[:8]}",
                    }
                    return _make_ok_envelope(
                        "diff_snapshots", tgt_man, data,
                        engine_tier="tier-0-fts5", privacy_mode=privacy_mode,
                        provenance_tiers=tiers, truncated=truncated, warnings=warnings,
                    )
                finally:
                    tgt_conn.close()
            finally:
                base_conn.close()
    except C36Error as exc:
        return _make_error_envelope("diff_snapshots", exc.error_code, privacy_mode=privacy_mode)


def check_index(
    mode_root: Path,
    *,
    max_age_hours: float = 24.0,
    privacy_mode: str = "redacted",
    mac_key: bytes | None = None,
) -> dict[str, Any]:
    try:
        root = reject_unsafe_root_string(mode_root)
        check_sentinel(root, privacy_mode)
        preflight = run_preflight(root, privacy_mode)
        verified = verify_catalog_against_manifests(root)
        cur = read_current_pointer(root, mac_key=mac_key)
        if cur is None:
            raise C36Error("NOT_FOUND")
        active = next((v for v in verified if v["snapshot_id"] == cur["snapshotId"]), None)
        if active is None:
            raise C36Error("INCOMPATIBLE_SCHEMA_VERSION")
        manifest = active["manifest"]

        now = dt.datetime.now(dt.timezone.utc)
        gen_dt = dt.datetime.strptime(manifest["generatedUtc"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
        build_age_h = round(max(0.0, (now - gen_dt).total_seconds() / 3600.0), 2)
        src_ages = [
            max(0.0, (now - dt.datetime.strptime(s["capturedUtc"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)).total_seconds() / 3600.0)
            for s in manifest.get("sources", [])
        ]
        oldest_h = round(max(src_ages), 2) if src_ages else None
        newest_h = round(min(src_ages), 2) if src_ages else None
        freshness = "fresh" if build_age_h <= max_age_hours else "stale"
        warnings: list[dict[str, str]] = []
        if not preflight["fts5Available"]:
            warnings.append({"code": "FTS5_UNAVAILABLE", "message": ERROR_TEMPLATES["FTS5_UNAVAILABLE"]})
        if freshness == "stale":
            warnings.append({"code": "INDEX_STALE", "message": "The active snapshot exceeds the configured freshness window."})

        lineage = [
            {
                "snapshotId": e["snapshot_id"],
                "parentSnapshotId": e["parent_snapshot_id"],
                "generation": e["generation"],
                "state": e["state"],
                "coverage": e["coverage"],
                "collectionStatus": e["collection_status"],
            }
            for e in verified
        ]
        vec_path = root / "vec.sqlite"
        shared_vec_bytes = vec_path.stat().st_size if vec_path.is_file() else 0
        total_fp = sum(dir_size_bytes(root / "snapshots" / e["snapshot_id"]) for e in verified)

        data = {
            "healthy": preflight["sentinelOk"] and preflight["atomicRenameOk"],
            "freshnessStatus": freshness,
            "buildAgeHours": build_age_h,
            "oldestSourceAgeHours": oldest_h,
            "newestSourceAgeHours": newest_h,
            "engineTier": manifest["engineTier"],
            "privacyMode": manifest["privacyMode"],
            "assessPin": manifest["assessPin"],
            "inventoryProvenanceCounts": manifest["inventoryProvenanceCounts"],
            "defaultVisibleProvenanceCounts": manifest["defaultVisibleProvenanceCounts"],
            "dbSizeBytes": manifest["dbSizeBytes"],
            "totalFootprintBytes": total_fp,
            "sharedVecBytes": shared_vec_bytes,
            "freeDiskBytes": preflight["freeDiskBytes"],
            "snapshotCount": len(verified),
            "retainedLineage": lineage,
            "fts5Available": preflight["fts5Available"],
            "persistenceMode": preflight["persistenceMode"],
            "tier1Available": bool(vec_path.is_file() and shared_vec_bytes > 0),
            "warnings": warnings,
        }
        env = _make_ok_envelope(
            "check_index", manifest, data,
            engine_tier=manifest["engineTier"], privacy_mode=privacy_mode, warnings=warnings,
        )
        # Validate our own envelope contract in tests/diagnostics cleanly.
        errs = validate_estate_index_response(env)
        if errs:
            raise C36Error("INCOMPATIBLE_SCHEMA_VERSION", "; ".join(errs[:2]))
        return env
    except C36Error as exc:
        return _make_error_envelope("check_index", exc.error_code, privacy_mode=privacy_mode)
