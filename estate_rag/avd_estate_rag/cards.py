"""Canonical Estate Card generator and exporter (foundation contract C36).

Personal project, not for production, as is; not affiliated with the author's employer,
Liquidware, ServiceNow or Microsoft.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ._c36_validators import (
    canonical_card_hashes,
    format_card_markdown,
    validate_estate_card,
)
from .security import C36Error, sanitize_text, validate_card_filename


def _fmt_num(value: float | None) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    return f"{float(value):.2f}"


def render_host_pool_body(
    entity_id: str,
    snapshot_id: str,
    pool: dict[str, Any],
    findings: list[dict[str, Any]],
    benchmarks: list[dict[str, Any]],
    decisions: list[dict[str, Any]],
    raid_items: list[dict[str, Any]],
    privacy_mode: str,
) -> str:
    """Render deterministic LF-only Markdown body for a host-pool Estate Card."""
    region = sanitize_text(pool.get("region", "unknown"), 64, 64)
    pool_type = sanitize_text(pool.get("poolType", "unknown"), 32, 32)
    load_balancer = sanitize_text(pool.get("loadBalancer", "unknown"), 32, 32)
    vm_sku = sanitize_text(pool.get("vmSku", "unknown"), 64, 64)
    scaling = sanitize_text(pool.get("scalingPlanMethod", "none"), 32, 32)
    entra_sso = sanitize_text(pool.get("entraSso", "unknown"), 32, 32)
    lines = [
        f"# Host Pool `{entity_id}` (`{snapshot_id}`)",
        "",
        (
            f"- **Facts (`C11`, `observed`):** type=`{pool_type}`, region=`{region}`, "
            f"load_balancer=`{load_balancer}`, vm_sku=`{vm_sku}`, "
            f"session_hosts=`{_fmt_num(pool.get('sessionHostCount', 0))}`, "
            f"max_session_limit=`{_fmt_num(pool.get('maxSessionLimit'))}`, "
            f"drain_mode_count=`{_fmt_num(pool.get('drainModeCount', 0))}`, "
            f"scaling_plan=`{scaling}`, entra_sso=`{entra_sso}`."
        ),
    ]
    if findings:
        f_parts = [f"{f['checkId']}={f['outcome']}({f['severity']})" for f in sorted(findings, key=lambda x: x["checkId"])]
        lines.append(f"- **Findings (`C21`, `observed`):** {', '.join(f'`{p}`' for p in f_parts)}.")
    else:
        lines.append("- **Findings (`C21`, `observed`):** none recorded.")
    if benchmarks:
        latest = sorted(benchmarks, key=lambda b: (b["completedUtc"], b["runId"]), reverse=True)[0]
        lines.append(
            f"- **Benchmarks (`C25`, `observed`):** latest `{latest['runId']}` "
            f"logon P95 `{_fmt_num(latest.get('logonP95Sec'))}s`, "
            f"RTT P95 `{_fmt_num(latest.get('rttP95Ms'))}ms`."
        )
    else:
        lines.append("- **Benchmarks (`C25`, `observed`):** none recorded.")
    dec_ids = sorted({d["recordId"] for d in decisions})
    raid_ids = sorted({r["recordId"] for r in raid_items})
    lines.append(
        f"- **Why & RAID (`vault-c18`/`vault-raid`, `approved`):** "
        f"decisions={', '.join(f'`{x}`' for x in dec_ids) or 'none'}, "
        f"open_raid={', '.join(f'`{x}`' for x in raid_ids) or 'none'}."
    )
    if privacy_mode == "redacted":
        tag_digest = sanitize_text(pool.get("tagDigest", "none"), 40, 40)
        lines.append(
            f"- **Tag summary (allowlisted enum/token only in `redacted`):** "
            f"`{json.dumps({'tag_digest': tag_digest}, sort_keys=True, separators=(',', ':'))}`"
        )
    elif pool.get("rawTagsSummary"):
        lines.append(
            f"- **Raw tags (`raw-local` sanitized):** "
            f"`{json.dumps(sanitize_text(pool['rawTagsSummary'], 256, 256))}`"
        )
    return "\n".join(lines) + "\n"


def render_snapshot_diff_body(
    entity_id: str,
    base_snapshot_id: str,
    target_snapshot_id: str,
    comparability: str,
    estate_drift_count: int,
    methodology_change_count: int,
    highlights: list[str],
) -> str:
    """Render deterministic LF-only Markdown body for a snapshot-diff Estate Card."""
    lines = [
        f"# Snapshot Diff `{entity_id}` (`{target_snapshot_id}`)",
        "",
        f"- **Base snapshot:** `{base_snapshot_id}`",
        f"- **Target snapshot:** `{target_snapshot_id}`",
        f"- **Comparability:** `{comparability}`.",
        f"- **Estate drift (`observed`):** `{estate_drift_count}` change(s).",
        f"- **Methodology change (`approved`):** `{methodology_change_count}` change(s).",
    ]
    if highlights:
        lines.append("- **Highlights:** " + "; ".join(sanitize_text(h, 120, 120) for h in highlights[:10]) + ".")
    return "\n".join(lines) + "\n"


def generate_card(
    *,
    card_type: str,
    entity_id: str,
    estate_id: str,
    snapshot_id: str,
    privacy_mode: str,
    provenance_tiers: list[str],
    structured_source_contracts: list[str],
    vault_sources: list[str],
    assess_refs: list[str],
    tags: list[str],
    body_md: str,
) -> dict[str, Any]:
    """Build and validate a canonical Estate Card record ready for SQLite and optional export."""
    clean_body = body_md.replace("\r\n", "\n").replace("\r", "\n")
    if not clean_body.endswith("\n"):
        clean_body += "\n"
    meta: dict[str, Any] = {
        "schema": "avd-estate-card/v1",
        "schema_version": "1.0.0",
        "card_type": card_type,
        "entity_id": entity_id,
        "estate_id": estate_id,
        "snapshot_id": snapshot_id,
        "privacy_mode": privacy_mode,
        "provenance_tiers": sorted(set(provenance_tiers)),
        "structured_source_contracts": sorted(set(structured_source_contracts)),
        "vault_sources": sorted(set(vault_sources)),
        "assess_refs": sorted(set(assess_refs)),
        "tags": sorted(set(tags))[:50],
        "body_sha256": "0" * 64,
    }
    _, body_sha = canonical_card_hashes(meta, clean_body)
    meta["body_sha256"] = body_sha
    meta_sha, _ = canonical_card_hashes(meta, clean_body)
    meta["metadata_sha256"] = meta_sha

    errs = validate_estate_card(meta, clean_body)
    if errs:
        raise C36Error("INCOMPATIBLE_SCHEMA_VERSION", "; ".join(errs[:3]))

    raw_md = format_card_markdown(meta, clean_body)
    return {
        "card_id": f"card-{card_type}-{entity_id}",
        "snapshot_id": snapshot_id,
        "card_type": card_type,
        "entity_id": entity_id,
        "provenance_tiers": meta["provenance_tiers"],
        "privacy_mode": privacy_mode,
        "metadata_sha256": meta_sha,
        "body_sha256": body_sha,
        "metadata": meta,
        "metadata_json": json.dumps(meta, sort_keys=True, separators=(",", ":"), ensure_ascii=True),
        "body_md": clean_body,
        "full_bytes": raw_md,
    }


def export_card_file(snapshot_dir: Path, card: dict[str, Any]) -> Path:
    """Materialize a canonical card under <snapshot-dir>/cards/<card-type>/<entity-key>.md."""
    filename = validate_card_filename(card["entity_id"])
    dest_dir = snapshot_dir / "cards" / card["card_type"]
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / filename
    dest.write_bytes(card["full_bytes"])
    return dest
