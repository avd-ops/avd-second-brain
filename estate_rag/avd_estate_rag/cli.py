"""JSON-stdout CLI entry point for the C36 Tier 0 AVD Estate RAG engine.

Personal project, not for production, as is; not affiliated with the author's employer,
Liquidware, ServiceNow or Microsoft.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from ._c36_validators import parse_json_strict
from .mcp_server import run_stdio_server
from .query import (
    check_index,
    diff_snapshots,
    explain_entity,
    query_estate,
    search_knowledge,
)
from .security import C36Error, emit_stderr_error, verify_raw_local_unlock
from .storage import prune_snapshots


def _emit_json(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n")
    sys.stdout.flush()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="AVD Estate RAG Tier 0 CLI (contract C36)")
    ap.add_argument("--root", required=True, help="OS-isolated privacy mode root directory")
    ap.add_argument("--privacy-mode", choices=("redacted", "raw-local"), default="redacted")
    ap.add_argument("--unlock-token-file", help="ACL-restricted token file required for raw-local mode")
    ap.add_argument("--verbose", action="store_true", help="Verbose stderr (raw-local only)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_search = sub.add_parser("search", help="Run search_knowledge")
    p_search.add_argument("query")
    p_search.add_argument("--scopes", nargs="+", default=["assess", "vault", "cards"])
    p_search.add_argument("--limit", type=int, default=10)
    p_search.add_argument("--snapshot-id")
    p_search.add_argument("--include-proposed", action="store_true")
    p_search.add_argument("--allow-linear-fallback", action="store_true")
    p_search.add_argument("--tier1-mode", choices=("none", "tier-1-onnx-vec", "tier-1-qmd"), default="none")
    p_search.add_argument("--tier1-pins", help="Path to tier1-pins.json for tier-1-onnx-vec")

    p_query = sub.add_parser("query", help="Run query_estate")
    p_query.add_argument("view")
    p_query.add_argument("--filters", help="JSON structured filter AST")
    p_query.add_argument("--limit", type=int, default=50)
    p_query.add_argument("--offset", type=int, default=0)
    p_query.add_argument("--snapshot-id")
    p_query.add_argument("--include-proposed", action="store_true")

    p_exp = sub.add_parser("explain", help="Run explain_entity")
    p_exp.add_argument("entity_id")
    p_exp.add_argument("--section", default="all")
    p_exp.add_argument("--section-limit", type=int, default=20)
    p_exp.add_argument("--offset", type=int, default=0)
    p_exp.add_argument("--snapshot-id")
    p_exp.add_argument("--include-proposed", action="store_true")

    p_diff = sub.add_parser("diff", help="Run diff_snapshots")
    p_diff.add_argument("base_snapshot_id")
    p_diff.add_argument("target_snapshot_id")
    p_diff.add_argument("--restrict-to-common-scope", action="store_true")
    p_diff.add_argument("--limit", type=int, default=50)
    p_diff.add_argument("--offset", type=int, default=0)
    p_diff.add_argument("--include-proposed", action="store_true")

    p_check = sub.add_parser("check", help="Run check_index")
    p_check.add_argument("--max-age-hours", type=float, default=24.0)

    p_prune = sub.add_parser("prune", help="Prune old snapshots with dual count+capacity retention")
    p_prune.add_argument("--keep-snapshots", type=int, default=5)
    p_prune.add_argument("--max-storage-mb", type=int, default=1024)

    p_vec = sub.add_parser("build-vec", help="Build optional Tier 1 vec.sqlite sidecar")
    p_vec.add_argument("--snapshot-id", required=True)
    p_vec.add_argument("--tier1-pins", default=str(Path(__file__).resolve().parents[1] / "tier1" / "tier1-pins.json"))
    p_vec.add_argument("--use-subprocess", action="store_true")

    sub.add_parser("serve-mcp", help="Run locked redacted-only stdio MCP server")

    args = ap.parse_args(argv)
    root = Path(args.root)
    mode = args.privacy_mode

    try:
        if mode == "raw-local":
            verify_raw_local_unlock(Path(args.unlock_token_file) if args.unlock_token_file else None)

        if args.cmd == "serve-mcp":
            if mode != "redacted":
                raise C36Error("NOT_FOUND", "default MCP server is redacted-only")
            return run_stdio_server(root)

        if args.cmd == "search":
            t1_mode = None if args.tier1_mode == "none" else args.tier1_mode
            t1_cfg = None
            if t1_mode == "tier-1-onnx-vec":
                from .tier1_supply_chain import verify_tier1_supply_chain

                pins_path = Path(args.tier1_pins) if args.tier1_pins else (Path(__file__).resolve().parents[1] / "tier1" / "tier1-pins.json")
                pins = verify_tier1_supply_chain(pins_path)
                t1_cfg = pins["models"][0]
            res = search_knowledge(
                root, args.query, args.scopes,
                limit=args.limit, snapshot_id=args.snapshot_id,
                privacy_mode=mode, include_proposed=args.include_proposed,
                allow_linear_fallback=args.allow_linear_fallback,
                tier1_mode=t1_mode, tier1_config=t1_cfg,
            )
        elif args.cmd == "query":
            filters = parse_json_strict(args.filters) if args.filters else None
            res = query_estate(
                root, args.view, filters,
                limit=args.limit, offset=args.offset,
                snapshot_id=args.snapshot_id, privacy_mode=mode,
                include_proposed=args.include_proposed,
            )
        elif args.cmd == "explain":
            res = explain_entity(
                root, args.entity_id,
                section=args.section, section_limit=args.section_limit,
                offset=args.offset, snapshot_id=args.snapshot_id,
                privacy_mode=mode, include_proposed=args.include_proposed,
            )
        elif args.cmd == "diff":
            res = diff_snapshots(
                root, args.base_snapshot_id, args.target_snapshot_id,
                restrict_to_common_scope=args.restrict_to_common_scope,
                limit=args.limit, offset=args.offset,
                privacy_mode=mode, include_proposed=args.include_proposed,
            )
        elif args.cmd == "check":
            res = check_index(root, max_age_hours=args.max_age_hours, privacy_mode=mode)
        elif args.cmd == "build-vec":
            from .tier1_supply_chain import verify_tier1_supply_chain
            from .tier1_vec import build_vec_sidecar

            pins = verify_tier1_supply_chain(Path(args.tier1_pins))
            res = build_vec_sidecar(
                root, args.snapshot_id, pins["models"][0],
                privacy_mode=mode, use_subprocess=args.use_subprocess,
            )
            _emit_json(res)
            return 0
        else:
            res = prune_snapshots(root, keep_snapshots=args.keep_snapshots, max_storage_mb=args.max_storage_mb)
            _emit_json(res)
            return 0

        _emit_json(res)
        return 1 if res.get("status") == "error" else 0
    except C36Error as exc:
        emit_stderr_error(exc.error_code, privacy_mode=mode, verbose=args.verbose, detail=exc.detail)
        return 1
    except ValueError as exc:
        emit_stderr_error("REQUEST_TOO_LARGE", privacy_mode=mode, verbose=args.verbose, detail=str(exc))
        return 1


if __name__ == "__main__":
    sys.exit(main())
