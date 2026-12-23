"""Option 1A optional Tier 1 vector sidecar (`vec.sqlite`) and killable subprocess embedder.

Python 3.10+ standard library only. Optional third-party packages (`sqlite-vec`,
`fastembed`, `onnxruntime`) are never imported at module load time and are never required
by Tier 0 or CI.

Security invariants (spec 6.2 and 9.2):
  - Vectors live exclusively in `<mode_root>/vec.sqlite`; `estate.sqlite` never calls
    `enable_load_extension(True)`.
  - On `vec.sqlite`, `enable_load_extension(True)` is scoped strictly to loading a
    SHA-256-verified extension binary and is immediately disabled in a `finally` block.
  - `vec_chunks.doc_kind` CHECK constraint enforces `('card', 'vault', 'assess')` so raw
    JSON contract rows are never embedded.
  - Generalized primary key: `(doc_kind, doc_id, chunk_id, content_sha256, embedding_config_sha256)`.
  - Inference runs in a killable subprocess with offline env guards and a bounded
    concurrency semaphore (`max_workers=1` default).

Personal project, not for production, as is; not affiliated with the author's employer,
Liquidware, ServiceNow or Microsoft.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import struct
import subprocess
import sys
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any

from .security import (
    MAX_SNIPPET_BYTES,
    MAX_SNIPPET_CODE_POINTS,
    C36Error,
    assert_safe_file_path,
    check_sentinel,
    reject_unsafe_root_string,
    sanitize_text,
)
from .storage import (
    acquire_reader_lease,
    acquire_write_lock,
    list_catalog_entries,
    open_readonly_sqlite,
    read_current_pointer,
)
from .tier1_supply_chain import (
    compute_embedding_config_sha256,
    offline_subprocess_env,
    verify_offline_artifact,
)

DEFAULT_VEC_DIMENSIONS = 128
DEFAULT_MIN_COSINE = 0.34
DEFAULT_DEADLINE_MS = 5000
_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)

# Domain concept-synonym clusters for the zero-dependency offline deterministic embedder.
_CONCEPT_CLUSTERS: dict[str, tuple[str, ...]] = {
    "c_logon_profile": (
        "logon", "login", "signin", "sign", "profile", "fslogix", "vhdx", "container",
        "startup", "slow", "boot", "mount", "shell", "desktop",
    ),
    "c_network_transport": (
        "shortpath", "udp", "rtt", "latency", "jitter", "transport", "network",
        "accelerated", "packet", "bandwidth", "lag", "sluggish", "connection", "disconnect",
    ),
    "c_scaling_capacity": (
        "scaling", "scale", "autoscale", "ramp", "capacity", "headroom", "depth", "breadth",
        "pooled", "drain", "draining", "session", "limit", "density", "utilization", "load",
    ),
    "c_gpu_graphics": (
        "gpu", "cad", "graphics", "3d", "render", "rendering", "nv12ads", "a10",
        "video", "visualization", "accelerated", "workstation", "modeling", "nvidia",
    ),
    "c_identity_auth": (
        "entra", "kerberos", "sso", "mfa", "conditional", "access", "auth", "authentication",
        "identity", "token", "device", "stale", "outlive", "purge", "cleanup", "orphan", "rebuild",
    ),
    "c_cost_optimization": (
        "cost", "idle", "shutdown", "right", "size", "advisor", "billing", "savings",
        "spend", "offhours", "unused", "deallocated", "expense", "budget", "startvm",
    ),
    "c_security_isolation": (
        "security", "private", "endpoint", "smb", "firewall", "nsg", "trusted", "launch",
        "encryption", "hardening", "isolation", "exposure", "public", "perimeter", "compliance",
    ),
    "c_health_maintenance": (
        "health", "agent", "heartbeat", "update", "updates", "window", "patching", "patch",
        "maintenance", "scheduled", "offline", "powered", "off", "sxs", "redundancy", "availability",
    ),
    "c_storage_files": (
        "storage", "files", "azure", "iops", "anf", "share", "quota", "throughput", "disk",
        "fslogix", "smb", "account",
    ),
    "c_decision_why": (
        "decision", "decisions", "why", "rationale", "accepted", "approved", "adr",
        "governance", "lifecycle", "chosen", "policy", "architecture",
    ),
    "c_raid_risk": (
        "risk", "raid", "assumption", "issue", "dependency", "blocker", "open", "mitigation",
        "concern", "warning", "gap",
    ),
    "c_benchmark_perf": (
        "benchmark", "benchmarks", "synthetic", "observational", "p95", "p50", "measurement",
        "baseline", "metric", "metrics", "comparison", "delta", "performance", "score",
    ),
    "c_fitness_rollout": (
        "fitness", "ring", "soak", "rollback", "canary", "validation", "outcome",
        "regression", "improved", "promotion", "verdict", "plan",
    ),
}

_TOKEN_TO_CLUSTERS: dict[str, list[str]] = {}
for _cid, _words in _CONCEPT_CLUSTERS.items():
    for _w in _words:
        _TOKEN_TO_CLUSTERS.setdefault(_w, []).append(_cid)


def _hash_feature(feature: str, dim: int) -> tuple[int, float]:
    digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
    val = int.from_bytes(digest[:4], "little")
    sign = 1.0 if (digest[4] & 1) == 0 else -1.0
    return val % dim, sign


def embed_text_stdlib(text: str, dimensions: int = DEFAULT_VEC_DIMENSIONS) -> list[float]:
    """Deterministic CPU-only concept+token hashed embedding (zero external dependencies)."""
    vec = [0.0] * dimensions
    clean = sanitize_text(text, max_code_points=4000, max_utf8_bytes=4000).casefold()
    tokens = _TOKEN_RE.findall(clean)
    if not tokens:
        return vec
    seen_clusters: dict[str, int] = {}
    for tok in tokens:
        idx, sign = _hash_feature(f"tok:{tok}", dimensions)
        vec[idx] += 0.9 * sign
        for cid in _TOKEN_TO_CLUSTERS.get(tok, ()):
            seen_clusters[cid] = seen_clusters.get(cid, 0) + 1
    for cid, count in seen_clusters.items():
        # Balanced concept cluster signal so paraphrased queries recall docs while
        # out-of-domain queries sharing one token stay below the abstention threshold.
        weight = 1.5 + (0.5 * math.log1p(count))
        idx, sign = _hash_feature(f"cls:{cid}", dimensions)
        vec[idx] += weight * sign
    norm = math.sqrt(sum(v * v for v in vec))
    if norm > 0.0:
        vec = [v / norm for v in vec]
    return vec


def pack_vector(vec: list[float]) -> bytes:
    return struct.pack(f"<{len(vec)}f", *vec)


def unpack_vector(blob: bytes, dimensions: int) -> list[float]:
    expected_bytes = dimensions * 4
    if len(blob) != expected_bytes:
        raise C36Error("INCOMPATIBLE_SCHEMA_VERSION", "vector blob length mismatch")
    return list(struct.unpack(f"<{dimensions}f", blob))


def cosine_similarity(a: list[float], b: list[float]) -> float:
    if len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


class SubprocessEmbedder:
    """Bounded, killable offline subprocess embedder for Tier 1 (spec 6.2 & 9.2)."""

    def __init__(
        self,
        *,
        dimensions: int = DEFAULT_VEC_DIMENSIONS,
        max_workers: int = 1,
        artifact_path: Path | None = None,
        artifact_sha256: str | None = None,
        worker_command: list[str] | None = None,
    ) -> None:
        self.dimensions = int(dimensions)
        self.max_workers = max(1, int(max_workers))
        self.semaphore = threading.BoundedSemaphore(self.max_workers)
        self.artifact_path = Path(artifact_path) if artifact_path is not None else None
        self.artifact_sha256 = artifact_sha256
        self.worker_command = list(worker_command) if worker_command else None
        self.active_count = 0
        self.max_observed_concurrency = 0
        self._lock = threading.Lock()

    def embed_texts(self, texts: list[str], *, deadline_ms: int = DEFAULT_DEADLINE_MS) -> list[list[float]]:
        if self.artifact_path is not None:
            if not self.artifact_sha256:
                raise C36Error("INCOMPATIBLE_SCHEMA_VERSION", "artifact_sha256 required for model verification")
            verify_offline_artifact(self.artifact_path, self.artifact_sha256)

        timeout_s = max(0.05, deadline_ms / 1000.0)
        if not self.semaphore.acquire(timeout=timeout_s):
            raise C36Error("OPERATION_TIMEOUT", "embedder semaphore timeout")
        try:
            with self._lock:
                self.active_count += 1
                self.max_observed_concurrency = max(self.max_observed_concurrency, self.active_count)

            cmd = self.worker_command or [
                sys.executable,
                "-m",
                "avd_estate_rag.tier1_vec",
                "--worker",
                "--dimensions",
                str(self.dimensions),
            ]
            env = offline_subprocess_env()
            estate_rag_dir = str(Path(__file__).resolve().parents[1])
            existing_pp = env.get("PYTHONPATH", "")
            env["PYTHONPATH"] = f"{estate_rag_dir}{os.pathsep}{existing_pp}" if existing_pp else estate_rag_dir

            payload = json.dumps({"texts": texts, "dimensions": self.dimensions}, ensure_ascii=True).encode("utf-8")
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
            )
            try:
                out_bytes, _ = proc.communicate(input=payload, timeout=timeout_s)
            except subprocess.TimeoutExpired as exc:
                proc.kill()
                proc.communicate()
                raise C36Error("OPERATION_TIMEOUT", "embedding subprocess killed on timeout") from exc

            if proc.returncode != 0:
                raise C36Error("INCOMPATIBLE_SCHEMA_VERSION", "embedding subprocess failed")
            try:
                parsed = json.loads(out_bytes.decode("utf-8"))
            except ValueError as exc:
                raise C36Error("INCOMPATIBLE_SCHEMA_VERSION", "invalid embedding worker output") from exc
            vectors = parsed.get("vectors")
            if not isinstance(vectors, list) or len(vectors) != len(texts):
                raise C36Error("INCOMPATIBLE_SCHEMA_VERSION", "embedding worker vector count mismatch")
            return [[float(x) for x in v] for v in vectors]
        finally:
            with self._lock:
                self.active_count -= 1
            self.semaphore.release()


def _init_vec_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS vec_meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS vec_chunks (
            doc_kind TEXT NOT NULL CHECK (doc_kind IN ('card', 'vault', 'assess')),
            doc_id TEXT NOT NULL,
            chunk_id INTEGER NOT NULL,
            content_sha256 TEXT NOT NULL,
            embedding_config_sha256 TEXT NOT NULL,
            snapshot_id TEXT NOT NULL,
            scope TEXT NOT NULL,
            provenance TEXT NOT NULL,
            privacy_mode TEXT NOT NULL,
            title TEXT NOT NULL,
            body TEXT NOT NULL,
            vector_blob BLOB NOT NULL,
            dimensions INTEGER NOT NULL,
            PRIMARY KEY (doc_kind, doc_id, chunk_id, content_sha256, embedding_config_sha256)
        );
        """
    )


def open_vec_sqlite(
    mode_root: Path,
    privacy_mode: str,
    *,
    readonly: bool = False,
    extension_path: Path | None = None,
    extension_sha256: str | None = None,
) -> sqlite3.Connection:
    """Open `<mode_root>/vec.sqlite` with isolated extension loading and sentinel checks."""
    root = reject_unsafe_root_string(mode_root)
    check_sentinel(root, privacy_mode)
    vec_path = root / "vec.sqlite"

    if readonly:
        assert_safe_file_path(vec_path)
        uri = f"file:{urllib.parse.quote(vec_path.resolve().as_posix(), safe='/:')}?mode=ro&immutable=1"
        conn = sqlite3.connect(uri, uri=True)
    else:
        if vec_path.exists():
            assert_safe_file_path(vec_path)
        conn = sqlite3.connect(str(vec_path))

    conn.row_factory = sqlite3.Row
    conn.enable_load_extension(False)

    if extension_path is not None:
        if not extension_sha256:
            conn.close()
            raise C36Error("INCOMPATIBLE_SCHEMA_VERSION", "extension_sha256 required")
        verify_offline_artifact(extension_path, extension_sha256)
        try:
            conn.enable_load_extension(True)
            conn.load_extension(str(Path(extension_path).resolve()))
        finally:
            conn.enable_load_extension(False)

    if readonly:
        row = conn.execute("SELECT value FROM vec_meta WHERE key = 'privacy_mode'").fetchone()
        if row is None or row[0] != privacy_mode:
            conn.close()
            raise C36Error("NOT_FOUND", "vec.sqlite privacy_mode mismatch")
    else:
        _init_vec_schema(conn)
    return conn


def prune_vec_orphans(
    mode_root: Path,
    privacy_mode: str = "redacted",
    active_embedding_config_sha256: str | None = None,
) -> dict[str, int]:
    """Delete vec_chunks rows whose snapshot_id is absent/retired in catalog.sqlite or config changed."""
    root = reject_unsafe_root_string(mode_root)
    check_sentinel(root, privacy_mode)
    vec_path = root / "vec.sqlite"
    if not vec_path.is_file():
        return {"removed": 0, "remaining": 0}

    live_snapshots = {
        e["snapshot_id"]
        for e in list_catalog_entries(root / "catalog.sqlite")
        if e["state"] != "retired"
    }
    conn = open_vec_sqlite(root, privacy_mode, readonly=False)
    try:
        rows = conn.execute(
            "SELECT doc_kind, doc_id, chunk_id, content_sha256, embedding_config_sha256, snapshot_id FROM vec_chunks"
        ).fetchall()
        removed = 0
        for row in rows:
            drop_snap = row["snapshot_id"] not in live_snapshots
            drop_cfg = (
                active_embedding_config_sha256 is not None
                and row["embedding_config_sha256"] != active_embedding_config_sha256
            )
            if drop_snap or drop_cfg:
                conn.execute(
                    "DELETE FROM vec_chunks WHERE doc_kind = ? AND doc_id = ? AND chunk_id = ? "
                    "AND content_sha256 = ? AND embedding_config_sha256 = ?",
                    (
                        row["doc_kind"],
                        row["doc_id"],
                        row["chunk_id"],
                        row["content_sha256"],
                        row["embedding_config_sha256"],
                    ),
                )
                removed += 1
        conn.commit()
        rem = int(conn.execute("SELECT COUNT(*) FROM vec_chunks").fetchone()[0])
        return {"removed": removed, "remaining": rem}
    finally:
        conn.close()


def _scope_to_doc_kind(scope: str) -> str:
    if scope == "cards":
        return "card"
    if scope == "vault":
        return "vault"
    if scope == "assess":
        return "assess"
    raise C36Error("INCOMPATIBLE_SCHEMA_VERSION", f"disallowed vector doc scope: {scope}")


def build_vec_sidecar(
    mode_root: Path,
    snapshot_id: str,
    tier1_config: dict[str, Any],
    *,
    privacy_mode: str = "redacted",
    embedder: SubprocessEmbedder | None = None,
    include_proposed: bool = False,
    mac_key: bytes | None = None,
    use_subprocess: bool = False,
) -> dict[str, Any]:
    """Build or refresh `<mode_root>/vec.sqlite` from sanitized `cards`, `vault`, and `assess` docs only."""
    root = reject_unsafe_root_string(mode_root)
    check_sentinel(root, privacy_mode)
    expected_cfg_sha = compute_embedding_config_sha256(tier1_config)
    cfg_sha = str(tier1_config.get("embeddingConfigSha256", ""))
    if cfg_sha != expected_cfg_sha:
        raise C36Error("INCOMPATIBLE_SCHEMA_VERSION", "embeddingConfigSha256 does not match tier1Config")
    dimensions = int(tier1_config["dimensions"])
    metric = str(tier1_config["distanceMetric"])

    snap_dir = root / "snapshots" / snapshot_id
    man_path = snap_dir / "manifest.json"
    if not man_path.is_file():
        raise C36Error("NOT_FOUND")
    manifest = json.loads(man_path.read_text(encoding="utf-8"))
    if manifest.get("privacyMode") != privacy_mode:
        raise C36Error("NOT_FOUND")
    cur = read_current_pointer(root, mac_key=mac_key)
    expected_db_sha = cur["dbSha256"] if (cur and cur["snapshotId"] == snapshot_id) else manifest["dbSha256"]

    tiers = ["observed", "approved", "proposed"] if include_proposed else ["observed", "approved"]
    prov_ph = ", ".join("?" for _ in tiers)

    with acquire_write_lock(root):
        est_conn = open_readonly_sqlite(
            snap_dir / "estate.sqlite",
            expected_mode=privacy_mode,
            expected_sha256=expected_db_sha,
        )
        try:
            doc_rows = est_conn.execute(
                f"SELECT doc_id, scope, provenance, title, body FROM docs_fts "
                f"WHERE scope IN ('cards', 'vault', 'assess') AND provenance IN ({prov_ph}) "
                f"ORDER BY scope ASC, doc_id ASC",
                tiers,
            ).fetchall()
        finally:
            est_conn.close()

        prepared: list[dict[str, Any]] = []
        texts: list[str] = []
        for row in doc_rows:
            doc_kind = _scope_to_doc_kind(row["scope"])
            clean_title = sanitize_text(row["title"], MAX_SNIPPET_CODE_POINTS, MAX_SNIPPET_BYTES)
            clean_body = sanitize_text(row["body"], max_code_points=4000, max_utf8_bytes=4000)
            content_text = f"{clean_title}\n{clean_body}"
            content_sha = hashlib.sha256(content_text.encode("utf-8")).hexdigest()
            prepared.append({
                "doc_kind": doc_kind,
                "doc_id": row["doc_id"],
                "chunk_id": 0,
                "content_sha256": content_sha,
                "scope": row["scope"],
                "provenance": row["provenance"],
                "title": clean_title,
                "body": sanitize_text(clean_body, MAX_SNIPPET_CODE_POINTS, MAX_SNIPPET_BYTES),
            })
            texts.append(content_text)

        if texts:
            if embedder is not None:
                vectors = embedder.embed_texts(texts)
            elif use_subprocess:
                vectors = SubprocessEmbedder(dimensions=dimensions).embed_texts(texts)
            else:
                vectors = [embed_text_stdlib(t, dimensions) for t in texts]
        else:
            vectors = []

        vec_conn = open_vec_sqlite(root, privacy_mode, readonly=False)
        try:
            meta_pairs = {
                "schema_version": "1.0.0",
                "privacy_mode": privacy_mode,
                "embedding_config_sha256": cfg_sha,
                "dimensions": str(dimensions),
                "distance_metric": metric,
            }
            for k, v in meta_pairs.items():
                vec_conn.execute(
                    "INSERT INTO vec_meta (key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (k, v),
                )
            for item, vec in zip(prepared, vectors):
                if len(vec) != dimensions:
                    raise C36Error("INCOMPATIBLE_SCHEMA_VERSION", "embedding vector dimension mismatch")
                vec_conn.execute(
                    "INSERT OR REPLACE INTO vec_chunks "
                    "(doc_kind, doc_id, chunk_id, content_sha256, embedding_config_sha256, "
                    "snapshot_id, scope, provenance, privacy_mode, title, body, vector_blob, dimensions) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        item["doc_kind"],
                        item["doc_id"],
                        item["chunk_id"],
                        item["content_sha256"],
                        cfg_sha,
                        snapshot_id,
                        item["scope"],
                        item["provenance"],
                        privacy_mode,
                        item["title"],
                        item["body"],
                        pack_vector(vec),
                        dimensions,
                    ),
                )
            vec_conn.commit()
        finally:
            vec_conn.close()

        pruned = prune_vec_orphans(root, privacy_mode, active_embedding_config_sha256=cfg_sha)
        vec_size = (root / "vec.sqlite").stat().st_size
        return {
            "snapshotId": snapshot_id,
            "indexedChunks": len(prepared),
            "prunedOrphans": pruned["removed"],
            "totalChunks": pruned["remaining"],
            "vecSizeBytes": vec_size,
            "embeddingConfigSha256": cfg_sha,
        }


def search_vec_sidecar(
    mode_root: Path,
    query: str,
    scopes: list[str],
    *,
    snapshot_id: str,
    privacy_mode: str = "redacted",
    provenance_tiers: tuple[str, ...] = ("observed", "approved"),
    embedding_config_sha256: str,
    limit: int = 10,
    deadline_ms: int = DEFAULT_DEADLINE_MS,
    embedder: SubprocessEmbedder | None = None,
    min_cosine: float = DEFAULT_MIN_COSINE,
) -> list[dict[str, Any]]:
    """Query `<mode_root>/vec.sqlite` strictly scoped by snapshot, provenance, and embedding config."""
    root = reject_unsafe_root_string(mode_root)
    check_sentinel(root, privacy_mode)
    vec_path = root / "vec.sqlite"
    if not vec_path.is_file():
        return []
    deadline = time.monotonic() + (deadline_ms / 1000.0)

    with acquire_reader_lease(root):
        conn = open_vec_sqlite(root, privacy_mode, readonly=True)
        try:
            dim_row = conn.execute("SELECT value FROM vec_meta WHERE key = 'dimensions'").fetchone()
            cfg_row = conn.execute("SELECT value FROM vec_meta WHERE key = 'embedding_config_sha256'").fetchone()
            if dim_row is None or cfg_row is None:
                return []
            if cfg_row[0] != embedding_config_sha256:
                raise C36Error("INCOMPATIBLE_SCHEMA_VERSION", "vec.sqlite embeddingConfigSha256 mismatch")
            dimensions = int(dim_row[0])

            if embedder is not None:
                q_vec = embedder.embed_texts([query], deadline_ms=deadline_ms)[0]
            else:
                q_vec = embed_text_stdlib(query, dimensions)

            scope_ph = ", ".join("?" for _ in scopes)
            prov_ph = ", ".join("?" for _ in provenance_tiers)
            rows = conn.execute(
                f"SELECT doc_id, scope, provenance, title, body, vector_blob, dimensions "
                f"FROM vec_chunks "
                f"WHERE snapshot_id = ? AND embedding_config_sha256 = ? AND privacy_mode = ? "
                f"AND scope IN ({scope_ph}) AND provenance IN ({prov_ph}) "
                f"ORDER BY scope ASC, doc_id ASC",
                [snapshot_id, embedding_config_sha256, privacy_mode, *scopes, *provenance_tiers],
            ).fetchall()

            hits: list[dict[str, Any]] = []
            for row in rows:
                if time.monotonic() >= deadline:
                    raise C36Error("OPERATION_TIMEOUT")
                d_vec = unpack_vector(row["vector_blob"], int(row["dimensions"]))
                sim = cosine_similarity(q_vec, d_vec)
                if sim < min_cosine:
                    continue
                hits.append({
                    "id": row["doc_id"],
                    "scope": row["scope"],
                    "score": round(float(sim), 4),
                    "provenanceTiers": [row["provenance"]],
                    "snippetProvenance": row["provenance"],
                    "citation": f"{row['scope']}:{row['doc_id']}",
                    "snippet": sanitize_text(row["body"], MAX_SNIPPET_CODE_POINTS, MAX_SNIPPET_BYTES),
                    "line": 1,
                    "abstentionApplied": False,
                })
            hits.sort(key=lambda h: (-h["score"], h["scope"], h["id"]))
            return hits[:limit]
        finally:
            conn.close()


def _worker_main(argv: list[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(description="Offline Tier 1 embedding worker")
    ap.add_argument("--worker", action="store_true")
    ap.add_argument("--dimensions", type=int, default=DEFAULT_VEC_DIMENSIONS)
    args = ap.parse_args(argv)
    if not args.worker:
        return 1
    req = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    dims = int(req.get("dimensions", args.dimensions))
    texts = req.get("texts") or []
    vectors = [embed_text_stdlib(str(t), dims) for t in texts]
    sys.stdout.write(json.dumps({"vectors": vectors}, separators=(",", ":"), ensure_ascii=True))
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(_worker_main())
