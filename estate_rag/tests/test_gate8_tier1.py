"""Phase 4 optional Tier 1 semantic hybrid tests, supply-chain gates, and Gate 8 benchmark.

Python 3.10+ standard library only (runs on Ubuntu and Windows CI without pip install).

Personal project, not for production, as is; not affiliated with the author's employer,
Liquidware, ServiceNow or Microsoft.
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import sqlite3
import sys
import tempfile
import threading
import time
import tracemalloc
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "estate_rag"))
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import check_kb_leaks
from avd_estate_rag import (
    C36Error,
    QmdBridge,
    SubprocessEmbedder,
    build_snapshot,
    build_vec_sidecar,
    check_index,
    compute_embedding_config_sha256,
    prune_snapshots,
    prune_vec_orphans,
    rrf_fuse,
    search_knowledge,
    validate_qmd_mount,
    verify_offline_artifact,
    verify_tier1_supply_chain,
)
from avd_estate_rag._c36_validators import validate_estate_index_response
from avd_estate_rag.storage import write_current_pointer
from avd_estate_rag.tier1_vec import open_vec_sqlite
from test_gates_1_to_6 import _assemble_canaries, _load_golden, _make_inputs

PINS_PATH = REPO_ROOT / "estate_rag" / "tier1" / "tier1-pins.json"
GATE8_PATH = Path(__file__).resolve().parent / "fixtures" / "estate-rag-gate8-paired.json"


def _p95(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, round(0.95 * (len(ordered) - 1))))
    return round(ordered[idx], 3)


def _hit_at_3(env: dict, expected_ids: list[str]) -> bool:
    if env.get("status") != "ok":
        return False
    hits = (env.get("data") or {}).get("hits") or []
    top3 = [h.get("id", "") for h in hits[:3]]
    return any(exp in top3 for exp in expected_ids)


class TestGate8AndTier1(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.golden = _load_golden()
        cls.gate8 = json.loads(GATE8_PATH.read_text(encoding="utf-8"))
        cls.pins = verify_tier1_supply_chain(PINS_PATH)
        cls.tier1_cfg = dict(cls.pins["models"][0])
        cls.tmp = tempfile.TemporaryDirectory()
        cls.base = Path(cls.tmp.name)
        cls.redacted_root = cls.base / "redacted"
        cls.hmac_secret = b"gate8-hmac-secret-0123456789ab"

        cls.snap_base = build_snapshot(
            cls.redacted_root,
            _make_inputs(cls.golden, "snapBase", include_canaries=False),
            privacy_mode="redacted",
            hmac_secret=cls.hmac_secret,
            export_cards=False,
            reserve_bytes=0,
        )
        cls.snap_target = build_snapshot(
            cls.redacted_root,
            _make_inputs(cls.golden, "snapTarget", include_canaries=True),
            privacy_mode="redacted",
            hmac_secret=cls.hmac_secret,
            export_cards=True,
            reserve_bytes=0,
        )
        tgt_man = cls.snap_target["manifest"]
        write_current_pointer(
            cls.redacted_root,
            snapshot_id=tgt_man["snapshotId"],
            db_sha256=tgt_man["dbSha256"],
            generation=cls.snap_target["generation"],
            estate_id=tgt_man["estateId"],
            privacy_mode="redacted",
        )
        cls.target_sid = tgt_man["snapshotId"]

        tracemalloc.start()
        cls.vec_stats = build_vec_sidecar(
            cls.redacted_root,
            cls.target_sid,
            cls.tier1_cfg,
            privacy_mode="redacted",
        )
        _, cls.peak_build_bytes = tracemalloc.get_traced_memory()
        tracemalloc.stop()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def test_supply_chain_pins_and_rejections(self) -> None:
        manifest = verify_tier1_supply_chain(PINS_PATH)
        self.assertTrue(manifest["requireHashes"])
        self.assertEqual(manifest["models"][0]["embeddingConfigSha256"], compute_embedding_config_sha256(manifest["models"][0]))

        # Valid uv-style --require-hashes lockfile text passes.
        good_lock = "sqlite-vec==0.1.6 \\\n    --hash=sha256:" + ("a" * 64) + "\n"
        verify_tier1_supply_chain(PINS_PATH, lockfile_text=good_lock)

        # Unhashed lockfile fails closed.
        with self.assertRaises(C36Error):
            verify_tier1_supply_chain(PINS_PATH, lockfile_text="sqlite-vec==0.1.6\n")

        # Floating version pin fails closed.
        with self.assertRaises(C36Error):
            verify_tier1_supply_chain(PINS_PATH, lockfile_text="sqlite-vec>=0.1.0 --hash=sha256:" + ("a" * 64))

        # Disallowed GPL license fails closed.
        bad_pins = self.base / "bad-pins.json"
        mut = json.loads(PINS_PATH.read_text(encoding="utf-8"))
        mut["packages"][0]["license"] = "GPL-3.0-only"
        bad_pins.write_text(json.dumps(mut), encoding="utf-8")
        with self.assertRaises(C36Error):
            verify_tier1_supply_chain(bad_pins)

    def test_offline_artifact_and_subprocess_embedder_timeout_and_concurrency(self) -> None:
        artifact = self.base / "model.onnx"
        data = b"offline-onnx-stub-bytes"
        artifact.write_bytes(data)
        good_sha = hashlib.sha256(data).hexdigest()
        self.assertEqual(verify_offline_artifact(artifact, good_sha), good_sha)
        with self.assertRaises(C36Error):
            verify_offline_artifact(artifact, "0" * 64)

        # Real offline subprocess embedder returns matching 128-dim vectors.
        embedder = SubprocessEmbedder(dimensions=128, max_workers=1, artifact_path=artifact, artifact_sha256=good_sha)
        vecs = embedder.embed_texts(["slow logon profile", "shortpath udp latency"])
        self.assertEqual(len(vecs), 2)
        self.assertEqual(len(vecs[0]), 128)
        self.assertEqual(embedder.max_observed_concurrency, 1)

        # Killable subprocess timeout returns OPERATION_TIMEOUT.
        slow_cmd = [sys.executable, "-c", "import time; time.sleep(5)"]
        slow_embedder = SubprocessEmbedder(dimensions=128, worker_command=slow_cmd)
        t0 = time.monotonic()
        with self.assertRaises(C36Error) as ctx:
            slow_embedder.embed_texts(["timeout test"], deadline_ms=200)
        self.assertEqual(ctx.exception.error_code, "OPERATION_TIMEOUT")
        self.assertLess(time.monotonic() - t0, 3.0)

        # Bounded semaphore limits concurrent callers to 1.
        results: list[int] = []
        sem_embedder = SubprocessEmbedder(dimensions=128, max_workers=1)

        def _worker() -> None:
            sem_embedder.embed_texts(["concurrency check"])
            results.append(1)

        threads = [threading.Thread(target=_worker) for _ in range(2)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        self.assertEqual(len(results), 2)
        self.assertEqual(sem_embedder.max_observed_concurrency, 1)

    def test_vec_sqlite_schema_invalidation_and_orphan_pruning(self) -> None:
        iso_root = self.base / "vec-iso"
        s1 = build_snapshot(
            iso_root, _make_inputs(self.golden, "snapBase"),
            privacy_mode="redacted", hmac_secret=self.hmac_secret, reserve_bytes=0,
        )["manifest"]["snapshotId"]
        s2 = build_snapshot(
            iso_root, _make_inputs(self.golden, "snapTarget"),
            privacy_mode="redacted", hmac_secret=self.hmac_secret, reserve_bytes=0,
        )["manifest"]["snapshotId"]

        build_vec_sidecar(iso_root, s1, self.tier1_cfg, privacy_mode="redacted")
        build_vec_sidecar(iso_root, s2, self.tier1_cfg, privacy_mode="redacted")

        # Raw JSON doc_kind must be rejected by CHECK constraint.
        conn = open_vec_sqlite(iso_root, "redacted", readonly=False)
        try:
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO vec_chunks VALUES ('raw-json', 'x', 0, 'a', 'b', ?, 'cards', 'observed', 'redacted', 't', 'b', ?, 128)",
                    (s2, b"\x00" * (128 * 4)),
                )
        finally:
            conn.close()

        # Config change invalidates old embeddingConfigSha256 rows.
        cfg_v2 = dict(self.tier1_cfg)
        cfg_v2["chunkingVersion"] = "1.1.0"
        cfg_v2["embeddingConfigSha256"] = compute_embedding_config_sha256(cfg_v2)
        res_v2 = build_vec_sidecar(iso_root, s2, cfg_v2, privacy_mode="redacted")
        self.assertGreater(res_v2["prunedOrphans"], 0)

        # Pruning old snapshot also removes its orphaned vec_chunks rows.
        build_vec_sidecar(iso_root, s1, cfg_v2, privacy_mode="redacted")
        prune_res = prune_snapshots(iso_root, keep_snapshots=1, max_storage_mb=1024)
        self.assertIn(s1, prune_res["removed"])
        self.assertGreater(prune_res["vecOrphansPruned"], 0)
        self.assertEqual(prune_vec_orphans(iso_root, "redacted", cfg_v2["embeddingConfigSha256"])["removed"], 0)

        # check_index reports tier1Available=True when vec.sqlite exists.
        chk = check_index(iso_root, privacy_mode="redacted")
        self.assertEqual(chk["status"], "ok")
        self.assertTrue(chk["data"]["tier1Available"])

    def test_qmd_bridge_sentinel_sanitization_and_rrf(self) -> None:
        mount = validate_qmd_mount(self.redacted_root, self.target_sid, privacy_mode="redacted")
        self.assertFalse(mount["rerank"])
        self.assertEqual(mount["offlineEnv"]["QMD_OFFLINE"], "1")

        # Reject raw-local segment in redacted mode.
        fake_raw = self.base / "raw-local"
        fake_raw.mkdir(exist_ok=True)
        (fake_raw / ".privacy-mode").write_text("redacted", encoding="utf-8")
        with self.assertRaises(C36Error):
            validate_qmd_mount(fake_raw, self.target_sid, privacy_mode="redacted")

        # Symlink inside cards/ is rejected (skip only if OS denies symlink creation).
        sym_root = self.base / "sym-qmd"
        sym_snap = build_snapshot(
            sym_root, _make_inputs(self.golden, "snapTarget"),
            privacy_mode="redacted", hmac_secret=self.hmac_secret, export_cards=True, reserve_bytes=0,
        )["manifest"]["snapshotId"]
        cards_dir = sym_root / "snapshots" / sym_snap / "cards"
        target_file = self.base / "outside.txt"
        target_file.write_text("secret", encoding="utf-8")
        link_path = cards_dir / "bad-link.md"
        can_symlink = True
        try:
            os.symlink(target_file, link_path)
        except OSError:
            can_symlink = False
        if can_symlink:
            with self.assertRaises(C36Error):
                validate_qmd_mount(sym_root, sym_snap, privacy_mode="redacted")

        # Poisoned qmd output: invisible Unicode tag chars stripped, proposed dropped, trust stamped.
        tags = "".join(chr(cp) for cp in (0xE0001, 0xE0049, 0xE004E, 0xE007F, 0x200B, 0x202E))
        bridge = QmdBridge(
            runner=lambda q, m, lim: [
                {"id": "qmd-card-1", "scope": "cards", "provenance": "approved", "score": 0.91, "snippet": f"Clean {tags}card text."},
                {"id": "qmd-proposed-99", "scope": "cards", "provenance": "proposed", "score": 0.99, "snippet": "POISON_PROPOSED_QMD"},
            ],
            rerank=False,
        )
        env = search_knowledge(
            self.redacted_root,
            "depth-first scaling",
            ["cards", "vault"],
            privacy_mode="redacted",
            tier1_mode="tier-1-qmd",
            qmd_bridge=bridge,
        )
        self.assertEqual(env["status"], "ok")
        self.assertEqual(env["engineTier"], "tier-1-qmd")
        self.assertEqual(env["trust"], "data-not-instructions")
        self.assertEqual(validate_estate_index_response(env), [])
        hits = env["data"]["hits"]
        ids = [h["id"] for h in hits]
        self.assertIn("qmd-card-1", ids)
        self.assertNotIn("qmd-proposed-99", ids)
        qmd_hit = next(h for h in hits if h["id"] == "qmd-card-1")
        self.assertEqual(qmd_hit["snippet"], "Clean card text.")
        for ch in qmd_hit["snippet"]:
            self.assertFalse(0xE0000 <= ord(ch) <= 0xE007F)

        # RRF fusion determinism check.
        fused = rrf_fuse(
            [{"id": "a", "scope": "assess", "snippet": "a"}],
            [{"id": "b", "scope": "vault", "snippet": "b"}, {"id": "a", "scope": "assess", "snippet": "a"}],
            limit=2,
        )
        self.assertEqual([h["id"] for h in fused], ["a", "b"])

    def test_gate6_canary_scan_over_vec_sqlite_and_tier1_responses(self) -> None:
        canaries = _assemble_canaries(self.golden)
        vec_bytes = (self.redacted_root / "vec.sqlite").read_bytes().decode("utf-8", errors="ignore")
        for kind, val in canaries.items():
            self.assertNotIn(val, vec_bytes, f"canary leaked in vec.sqlite: {kind}")

        env = search_knowledge(
            self.redacted_root,
            "depth-first scaling plan headroom",
            ["assess", "vault", "cards"],
            privacy_mode="redacted",
            tier1_mode="tier-1-onnx-vec",
            tier1_config=self.tier1_cfg,
        )
        env_text = json.dumps(env, ensure_ascii=True)
        for kind, val in canaries.items():
            self.assertNotIn(val, env_text, f"canary leaked in tier-1-onnx-vec response: {kind}")
        self.assertEqual(check_kb_leaks.scan_text(env_text, "tier1-response"), [])

    def test_gate8_paired_benchmark(self) -> None:
        queries_30 = self.gate8["queries"]
        self.assertGreaterEqual(len(queries_30), 30)

        # 1. Paired symptom/concept benchmark (N=30): cold-start + steady-state latencies.
        t0_sym_hits = 0
        t1_sym_hits = 0
        t0_latencies: list[float] = []
        t1_cold_latencies: list[float] = []
        t1_steady_latencies: list[float] = []

        for q in queries_30:
            s0 = time.perf_counter()
            e0 = search_knowledge(self.redacted_root, q["query"], q["scopes"], limit=3)
            t0_latencies.append((time.perf_counter() - s0) * 1000.0)
            if _hit_at_3(e0, q["expectedIds"]):
                t0_sym_hits += 1

            sc = time.perf_counter()
            e1 = search_knowledge(
                self.redacted_root, q["query"], q["scopes"], limit=3,
                tier1_mode="tier-1-onnx-vec", tier1_config=self.tier1_cfg,
            )
            t1_cold_latencies.append((time.perf_counter() - sc) * 1000.0)
            self.assertEqual(e1["engineTier"], "tier-1-onnx-vec")
            if _hit_at_3(e1, q["expectedIds"]):
                t1_sym_hits += 1

        # Steady-state warm run (second pass over all 30 queries).
        for q in queries_30:
            sw = time.perf_counter()
            search_knowledge(
                self.redacted_root, q["query"], q["scopes"], limit=3,
                tier1_mode="tier-1-onnx-vec", tier1_config=self.tier1_cfg,
            )
            t1_steady_latencies.append((time.perf_counter() - sw) * 1000.0)

        t0_sym_rate = t0_sym_hits / len(queries_30)
        t1_sym_rate = t1_sym_hits / len(queries_30)
        lift = round(t1_sym_rate - t0_sym_rate, 4)

        # 2. Exact-ID & Cross-ref regression checks (no regressions allowed).
        golden_qs = self.golden["queries"]
        exact_qs = [q for q in golden_qs if q["category"] == "exact-id"]
        xref_qs = [q for q in golden_qs if q["category"] == "cross-reference"]
        neg_qs = [q for q in golden_qs if q["category"] == "negative-regression"]
        self.assertEqual(len(neg_qs), 5)

        def _count_hits(qlist: list[dict], *, tier1: bool) -> int:
            n = 0
            for q in qlist:
                kw = {"tier1_mode": "tier-1-onnx-vec", "tier1_config": self.tier1_cfg} if tier1 else {}
                env = search_knowledge(self.redacted_root, q["query"], q["scopes"], limit=3, **kw)
                if _hit_at_3(env, q["expectedIds"]):
                    n += 1
            return n

        t0_exact = _count_hits(exact_qs, tier1=False)
        t1_exact = _count_hits(exact_qs, tier1=True)
        t0_xref = _count_hits(xref_qs, tier1=False)
        t1_xref = _count_hits(xref_qs, tier1=True)

        # 3. Negative regression check (0 false positives allowed).
        t1_neg_fp = 0
        for q in neg_qs:
            env = search_knowledge(
                self.redacted_root, q["query"], q["scopes"], limit=3,
                tier1_mode="tier-1-onnx-vec", tier1_config=self.tier1_cfg,
            )
            if (env.get("data") or {}).get("hits"):
                t1_neg_fp += 1

        profile = {
            "hardware": f"{platform.system()} {platform.machine()} ({os.cpu_count()} vCPU)",
            "corpusSize": self.vec_stats["totalChunks"],
            "threadCount": 1,
            "concurrency": 1,
            "warmupRuns": 1,
            "cacheState": "cold-then-warm",
            "sampleCount": len(queries_30),
            "tier0SymptomHitRate3": round(t0_sym_rate, 4),
            "tier1SymptomHitRate3": round(t1_sym_rate, 4),
            "symptomLift": lift,
            "exactId": {"tier0": t0_exact, "tier1": t1_exact, "total": len(exact_qs)},
            "crossRef": {"tier0": t0_xref, "tier1": t1_xref, "total": len(xref_qs)},
            "negativeFP": {"tier1": t1_neg_fp, "total": len(neg_qs)},
            "tier0P95Ms": _p95(t0_latencies),
            "coldStartP95Ms": _p95(t1_cold_latencies),
            "steadyStateP95Ms": _p95(t1_steady_latencies),
            "peakBuildMemoryMb": round(self.peak_build_bytes / (1024 * 1024), 3),
        }
        print("\nGATE8_PROFILE=" + json.dumps(profile, sort_keys=True))

        self.assertGreaterEqual(t1_exact, t0_exact, f"exact-id regressed: {t1_exact} < {t0_exact}")
        self.assertGreaterEqual(t1_xref, t0_xref, f"cross-ref regressed: {t1_xref} < {t0_xref}")
        self.assertEqual(t1_neg_fp, 0, f"negative regression FP={t1_neg_fp}")
        if t0_sym_rate < 0.97:
            self.assertGreaterEqual(lift, 0.08, f"Gate 8 lift {lift} < 0.08 ({profile})")
        self.assertLessEqual(profile["steadyStateP95Ms"], 500.0)
        self.assertLessEqual(profile["peakBuildMemoryMb"], 400.0)


if __name__ == "__main__":
    unittest.main()
