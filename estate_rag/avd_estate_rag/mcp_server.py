"""Thin stdlib stdio MCP JSON-RPC 2.0 server for C36 (LOCKED redacted-only default).

Exposes strictly the 5 typed operations with NEITHER privacy_mode NOR include_proposed
arguments in tool schemas or handlers. Any escalation argument is rejected.

Personal project, not for production, as is; not affiliated with the author's employer,
Liquidware, ServiceNow or Microsoft.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from ._c36_validators import ERROR_TEMPLATES
from .query import (
    _make_error_envelope,
    check_index,
    diff_snapshots,
    explain_entity,
    query_estate,
    search_knowledge,
)

MCP_PROTOCOL_VERSION = "2024-11-05"

TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "search_knowledge",
        "description": "Search pinned avd-assess docs, approved vault Markdown, and Estate Cards (redacted-only, observed+approved).",
        "inputSchema": {
            "type": "object",
            "required": ["query", "scopes"],
            "additionalProperties": False,
            "properties": {
                "query": {"type": "string", "minLength": 1, "maxLength": 512},
                "scopes": {"type": "array", "minItems": 1, "maxItems": 3, "items": {"enum": ["assess", "vault", "cards"]}},
                "limit": {"type": "integer", "minimum": 1, "maximum": 25},
                "snapshot_id": {"type": "string"},
            },
        },
    },
    {
        "name": "query_estate",
        "description": "Exact filtering over allowlisted preaggregated C36 SQLite views (redacted-only, no raw SQL).",
        "inputSchema": {
            "type": "object",
            "required": ["view"],
            "additionalProperties": False,
            "properties": {
                "view": {"enum": ["v_host_pools", "v_findings_summary", "v_benchmarks_latest", "v_fitness_outcomes", "v_raid_open"]},
                "filters": {"type": "object"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 200},
                "offset": {"type": "integer", "minimum": 0, "maximum": 10000},
                "snapshot_id": {"type": "string"},
            },
        },
    },
    {
        "name": "explain_entity",
        "description": "One-call join uniting C11 facts, C21 findings, C25 benchmarks, C35 fitness, assess links, C18 decisions, and RAID items.",
        "inputSchema": {
            "type": "object",
            "required": ["entity_id"],
            "additionalProperties": False,
            "properties": {
                "entity_id": {"type": "string"},
                "section": {"enum": ["all", "facts", "findings", "benchmarks", "fitness", "assessLinks", "decisions", "raidItems", "remediationHints"]},
                "section_limit": {"type": "integer", "minimum": 1, "maximum": 50},
                "offset": {"type": "integer", "minimum": 0, "maximum": 10000},
                "snapshot_id": {"type": "string"},
            },
        },
    },
    {
        "name": "diff_snapshots",
        "description": "Compare two immutable snapshots inside the same redacted estate, separating estate drift from methodology change.",
        "inputSchema": {
            "type": "object",
            "required": ["base_snapshot_id", "target_snapshot_id"],
            "additionalProperties": False,
            "properties": {
                "base_snapshot_id": {"type": "string"},
                "target_snapshot_id": {"type": "string"},
                "restrict_to_common_scope": {"type": "boolean"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 200},
                "offset": {"type": "integer", "minimum": 0, "maximum": 10000},
            },
        },
    },
    {
        "name": "check_index",
        "description": "Inspect index health, freshness, lineage, integrity, storage footprint, and environment preflight.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "max_age_hours": {"type": "number", "exclusiveMinimum": 0, "maximum": 8760},
            },
        },
    },
]

_ALLOWED_ARGS: dict[str, frozenset[str]] = {
    t["name"]: frozenset(t["inputSchema"]["properties"].keys()) for t in TOOL_DEFINITIONS
}


def dispatch_tool(redacted_root: Path, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Dispatch a locked redacted-only tool call; reject unknown or escalation arguments."""
    if name not in _ALLOWED_ARGS:
        return _make_error_envelope("check_index", "NOT_FOUND", privacy_mode="redacted")
    if not isinstance(arguments, dict):
        return _make_error_envelope(name, "REQUEST_TOO_LARGE", privacy_mode="redacted")
    # Block privacy_mode / include_proposed / any unexpected key.
    if set(arguments.keys()) - _ALLOWED_ARGS[name]:
        return _make_error_envelope(name, "REQUEST_TOO_LARGE", privacy_mode="redacted")

    if name == "search_knowledge":
        return search_knowledge(
            redacted_root,
            arguments.get("query", ""),
            arguments.get("scopes"),
            limit=arguments.get("limit", 10),
            snapshot_id=arguments.get("snapshot_id"),
            privacy_mode="redacted",
            include_proposed=False,
        )
    if name == "query_estate":
        return query_estate(
            redacted_root,
            arguments.get("view", ""),
            arguments.get("filters"),
            limit=arguments.get("limit", 50),
            offset=arguments.get("offset", 0),
            snapshot_id=arguments.get("snapshot_id"),
            privacy_mode="redacted",
            include_proposed=False,
        )
    if name == "explain_entity":
        return explain_entity(
            redacted_root,
            arguments.get("entity_id", ""),
            section=arguments.get("section", "all"),
            section_limit=arguments.get("section_limit", 20),
            offset=arguments.get("offset", 0),
            snapshot_id=arguments.get("snapshot_id"),
            privacy_mode="redacted",
            include_proposed=False,
        )
    if name == "diff_snapshots":
        return diff_snapshots(
            redacted_root,
            arguments.get("base_snapshot_id", ""),
            arguments.get("target_snapshot_id", ""),
            restrict_to_common_scope=bool(arguments.get("restrict_to_common_scope", False)),
            limit=arguments.get("limit", 50),
            offset=arguments.get("offset", 0),
            privacy_mode="redacted",
            include_proposed=False,
        )
    return check_index(
        redacted_root,
        max_age_hours=float(arguments.get("max_age_hours", 24.0)),
        privacy_mode="redacted",
    )


def handle_jsonrpc_request(redacted_root: Path, message: dict[str, Any]) -> dict[str, Any] | None:
    method = message.get("method")
    req_id = message.get("id")
    if method == "notifications/initialized":
        return None
    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "avd-estate-rag", "version": "1.0.0"},
            },
        }
    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOL_DEFINITIONS}}
    if method == "tools/call":
        params = message.get("params") or {}
        tool_name = params.get("name", "")
        args = params.get("arguments") or {}
        envelope = dispatch_tool(redacted_root, tool_name, args)
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps(envelope, sort_keys=True, separators=(",", ":"), ensure_ascii=True),
                    }
                ],
                "isError": envelope["status"] == "error",
            },
        }
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": ERROR_TEMPLATES["NOT_FOUND"]},
    }


def run_stdio_server(redacted_root: Path, stdin=None, stdout=None) -> int:
    in_stream = stdin if stdin is not None else sys.stdin
    out_stream = stdout if stdout is not None else sys.stdout
    for line in in_stream:
        raw = line.strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw)
        except ValueError:
            err = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": ERROR_TEMPLATES["REQUEST_TOO_LARGE"]}}
            out_stream.write(json.dumps(err, ensure_ascii=True) + "\n")
            out_stream.flush()
            continue
        resp = handle_jsonrpc_request(redacted_root, msg)
        if resp is not None:
            out_stream.write(json.dumps(resp, ensure_ascii=True) + "\n")
            out_stream.flush()
    return 0
