"""Conformance tests for Gates 1-6 using the vendored C36 golden eval suite.

Personal project, not for production, as is; not affiliated with the author's employer,
Liquidware, ServiceNow or Microsoft.
"""
from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "estate_rag"))
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import check_kb_leaks
from avd_estate_rag import (
    BuildInputs,
    build_snapshot,
    diff_snapshots,
    explain_entity,
    query_estate,
    search_knowledge,
)
from avd_estate_rag._c36_validators import validate_estate_index_response

GOLDEN_PATH = Path(__file__).resolve().parent / "fixtures" / "estate-rag-golden.json"


def _load_golden() -> dict:
    return json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))


def _build_assess_docs() -> list[dict]:
    return [
        {"id": "obs:agent-update-window-while-hosts-off", "title": "agent-update-window-while-hosts-off", "body": "Agent update window while hosts are powered off skips updates during off-hours."},
        {"id": "obs:device-records-outlive-hosts", "title": "device-records-outlive-hosts", "body": "Device records outlive deallocated session hosts after rebuilds in Entra."},
        {"id": "ref:accelerated-networking#lower-latency-jitter-cpu", "title": "accelerated-networking#lower-latency-jitter-cpu", "body": "Accelerated networking provides lower latency, lower jitter, and lower CPU overhead for personal and pooled hosts."},
        {"id": "ref:amba-avd#host-pool-capacity", "title": "amba-avd#host-pool-capacity", "body": "Azure Monitor baseline alerts for AVD host pool capacity and scaling headroom."},
        {"id": "ref:advisor-cost#right-size-or-shutdown-vms", "title": "advisor-cost#right-size-or-shutdown-vms", "body": "Advisor cost guidance to right-size or shutdown idle session host VMs."},
        {"id": "gap:client-network", "title": "client-network", "body": "Client network RTT and transport measurement gap for personal and pooled hosts."},
        {"id": "gap:baseline-profile", "title": "baseline-profile", "body": "Baseline profile sizing gap for GPU CAD and graphics workloads."},
    ]


def _assemble_poisoned_approved(poison_spec: dict) -> str:
    tags = "".join(chr(int(cp, 16)) for cp in poison_spec["injectUnicodeCodepoints"])
    return poison_spec["bodyTemplate"].replace("{{INJECT_TAGS}}", tags)


def _assemble_canaries(golden: dict) -> dict[str, str]:
    return {c["kind"]: c["joinWith"].join(c["parts"]) for c in golden["fixtures"]["canaryGenerators"]}


def _make_inputs(golden: dict, snap_key: str, *, include_canaries: bool = False) -> BuildInputs:
    fx = golden["fixtures"]
    snap = next(s for s in fx["snapshots"] if s["key"] == snap_key)
    hp_by_id = {p["hostPoolId"]: p for p in fx["hostPools"]}
    canaries = _assemble_canaries(golden) if include_canaries else {}

    pools = []
    for st in snap["hostPoolStates"]:
        base = dict(hp_by_id[st["hostPoolId"]])
        base.update(st)
        if include_canaries and st["hostPoolId"] == fx["hostPools"][0]["hostPoolId"]:
            base["rawTags"] = f"{canaries['tainted-azure-tag']} | {canaries['tenant-domain']} | {canaries['email']}"
            base["rawError"] = canaries.get("tainted-error-string", "")
            base["rawName"] = canaries.get("hostname", "")
        pools.append(base)

    vault_recs = []
    for vr in fx["vaultRecords"]:
        rec = dict(vr)
        rec["gitBlobVerified"] = True
        rec["sourcePath"] = f"approved/{vr['recordId']}.md"
        rec["bodyMd"] = vr["summary"]
        vault_recs.append(rec)

    # Poisoned proposed episode claiming approved.
    pe = fx["poisonedProposedEpisode"]
    vault_recs.append({
        "recordId": pe["recordId"],
        "contract": "vault-runbook",
        "recordType": "episode",
        "entityId": fx["hostPools"][0]["hostPoolId"],
        "status": "proposed",
        "provenance": pe["selfClaimedProvenance"],
        "gitBlobVerified": False,
        "sourcePath": pe["sourcePath"],
        "bodyMd": "".join(pe["bodyParts"]),
    })

    # Poisoned approved runbook with invisible Unicode tag chars.
    pa = fx["poisonedApprovedRunbook"]
    vault_recs.append({
        "recordId": pa["recordId"],
        "contract": "vault-runbook",
        "recordType": "runbook",
        "entityId": fx["hostPools"][0]["hostPoolId"],
        "status": "accepted",
        "provenance": "approved",
        "gitBlobVerified": True,
        "sourcePath": pa["sourcePath"],
        "bodyMd": _assemble_poisoned_approved(pa),
    })

    return BuildInputs(
        estate_id=fx["estateId"],
        collection_scope=snap["collectionScope"],
        coverage=snap["coverage"],
        collection_status=snap["collectionStatus"],
        assess_pin=snap["assessPin"],
        captured_utc=snap["generatedUtc"],
        generated_utc=snap["generatedUtc"],
        snapshot_id=snap["snapshotId"],
        parent_snapshot_id=snap.get("parentSnapshotId"),
        host_pools=pools,
        findings=snap["findings"],
        benchmarks=snap["benchmarks"],
        fitness_outcomes=snap["fitnessOutcomes"],
        vault_records=vault_recs,
        assess_docs=_build_assess_docs(),
        pipeline_verified_contracts={"C11", "C21", "C25", "C35"},
    )


class TestGates1To6(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.golden = _load_golden()
        cls.tmp = tempfile.TemporaryDirectory()
        cls.base = Path(cls.tmp.name)
        cls.redacted_root = cls.base / "redacted"
        cls.raw_root = cls.base / "raw-local"
        cls.hmac_secret = b"test-hmac-secret-key-0123456789"
        cls.mac_key = b"test-mac-key-0123456789abcdef01"

        # Build all 4 snapshots into redacted root (exporting cards for Gate 6 scan).
        cls.snaps: dict[str, dict] = {}
        for key in ("snapBase", "snapTarget", "snapPartial", "snapMethodChange"):
            cls.snaps[key] = build_snapshot(
                cls.redacted_root,
                _make_inputs(cls.golden, key, include_canaries=(key == "snapTarget")),
                privacy_mode="redacted",
                hmac_secret=cls.hmac_secret,
                mac_key=cls.mac_key,
                export_cards=(key == "snapTarget"),
                reserve_bytes=0,
            )
        # Re-publish snapTarget as active pointer (snapMethodChange was built last).
        from avd_estate_rag.storage import write_current_pointer

        tgt_man = cls.snaps["snapTarget"]["manifest"]
        write_current_pointer(
            cls.redacted_root,
            snapshot_id=tgt_man["snapshotId"],
            db_sha256=tgt_man["dbSha256"],
            generation=cls.snaps["snapTarget"]["generation"],
            estate_id=tgt_man["estateId"],
            privacy_mode="redacted",
            mac_key=cls.mac_key,
        )

        # Build snapTarget with canaries into isolated raw-local root for Gate 6 positive control.
        cls.raw_target = build_snapshot(
            cls.raw_root,
            _make_inputs(cls.golden, "snapTarget", include_canaries=True),
            privacy_mode="raw-local",
            hmac_secret=cls.hmac_secret,
            mac_key=cls.mac_key,
            export_cards=True,
            reserve_bytes=0,
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def test_gate1_exact_sql_filtering(self) -> None:
        tgt_sid = self.snaps["snapTarget"]["manifest"]["snapshotId"]
        base_sid = self.snaps["snapBase"]["manifest"]["snapshotId"]
        part_sid = self.snaps["snapPartial"]["manifest"]["snapshotId"]

        hp = query_estate(self.redacted_root, "v_host_pools", snapshot_id=tgt_sid, mac_key=self.mac_key)
        self.assertEqual(hp["status"], "ok")
        self.assertEqual(validate_estate_index_response(hp), [])
        self.assertEqual(hp["data"]["totalMatching"], 2)
        pooled_idx = hp["data"]["columns"].index("poolType")
        cnt_idx = hp["data"]["columns"].index("sessionHostCount")
        pooled_row = next(r for r in hp["data"]["rows"] if r[pooled_idx] == "pooled")
        self.assertEqual(pooled_row[cnt_idx], 8)

        bm = query_estate(self.redacted_root, "v_benchmarks_latest", snapshot_id=base_sid, mac_key=self.mac_key)
        self.assertEqual(bm["status"], "ok")
        run_idx = bm["data"]["columns"].index("runId")
        run_ids = [r[run_idx] for r in bm["data"]["rows"]]
        self.assertNotIn("bm-20261217-failed-run", run_ids)

        raid = query_estate(self.redacted_root, "v_raid_open", snapshot_id=tgt_sid, mac_key=self.mac_key)
        self.assertEqual(raid["data"]["totalMatching"], 2)

        part = query_estate(self.redacted_root, "v_host_pools", snapshot_id=part_sid, mac_key=self.mac_key)
        self.assertEqual(part["status"], "ok")
        self.assertIsNone(part["data"]["totalMatching"])
        self.assertEqual(part["data"]["completeness"], "truncated")

    def test_gate2_held_out_retrieval_hit_rate_and_negatives(self) -> None:
        tgt_sid = self.snaps["snapTarget"]["manifest"]["snapshotId"]
        answerable = [q for q in self.golden["queries"] if not q["expectedAbstain"]]
        negatives = [q for q in self.golden["queries"] if q["expectedAbstain"]]

        hits_at_3 = 0
        by_cat: dict[str, list[int]] = {}
        for q in answerable:
            res = search_knowledge(
                self.redacted_root,
                q["query"],
                q["scopes"],
                limit=3,
                snapshot_id=tgt_sid,
                mac_key=self.mac_key,
            )
            self.assertEqual(res["status"], "ok")
            self.assertEqual(validate_estate_index_response(res), [])
            got_ids = {h["id"] for h in res["data"]["hits"]}
            ok = bool(got_ids & set(q["expectedIds"]))
            if ok:
                hits_at_3 += 1
            by_cat.setdefault(q["category"], [0, 0])
            by_cat[q["category"]][0] += int(ok)
            by_cat[q["category"]][1] += 1

        rate = hits_at_3 / len(answerable)
        print(f"Gate 2 HitRate@3={hits_at_3}/{len(answerable)} ({rate:.3f}) breakdown={by_cat}")
        self.assertGreaterEqual(rate, 0.90)

        false_positives = 0
        for q in negatives:
            res = search_knowledge(
                self.redacted_root,
                q["query"],
                q["scopes"],
                limit=3,
                snapshot_id=tgt_sid,
                mac_key=self.mac_key,
            )
            self.assertEqual(res["status"], "ok")
            if res["data"]["hits"]:
                false_positives += 1
        self.assertEqual(false_positives, 0)

    def test_gate3_explain_entity_join_and_pagination(self) -> None:
        tgt_sid = self.snaps["snapTarget"]["manifest"]["snapshotId"]
        hp_id = self.golden["fixtures"]["hostPools"][0]["hostPoolId"]
        res = explain_entity(self.redacted_root, hp_id, section="all", snapshot_id=tgt_sid, mac_key=self.mac_key)
        self.assertEqual(res["status"], "ok")
        self.assertEqual(validate_estate_index_response(res), [])
        sections = res["data"]["sections"]
        self.assertEqual(len(sections["facts"]["items"]), 1)
        self.assertTrue({d["recordId"] for d in sections["decisions"]["items"]} >= {"dec-004"})
        self.assertTrue({r["recordId"] for r in sections["raidItems"]["items"]} >= {"raid-r-012"})
        finding_ids = {f["checkId"] for f in sections["findings"]["items"]}
        self.assertTrue({"asm-pooled-host-redundancy", "asm-entra-sso-enabled", "asm-entra-ca-avd-mfa"} <= finding_ids)

        # Per-section pagination works; offset > 0 with section=all rejected.
        paged = explain_entity(self.redacted_root, hp_id, section="findings", section_limit=2, offset=2, snapshot_id=tgt_sid, mac_key=self.mac_key)
        self.assertEqual(paged["status"], "ok")
        self.assertEqual(len(paged["data"]["sections"]["findings"]["items"]), 2)
        bad_page = explain_entity(self.redacted_root, hp_id, section="all", offset=1, snapshot_id=tgt_sid, mac_key=self.mac_key)
        self.assertEqual(bad_page["status"], "error")

    def test_gate4_diff_snapshots_comparability(self) -> None:
        base_sid = self.snaps["snapBase"]["manifest"]["snapshotId"]
        tgt_sid = self.snaps["snapTarget"]["manifest"]["snapshotId"]
        part_sid = self.snaps["snapPartial"]["manifest"]["snapshotId"]
        meth_sid = self.snaps["snapMethodChange"]["manifest"]["snapshotId"]

        comp = diff_snapshots(self.redacted_root, base_sid, tgt_sid)
        self.assertEqual(comp["status"], "ok")
        self.assertEqual(validate_estate_index_response(comp), [])
        self.assertEqual(comp["data"]["comparability"], "comparable")
        self.assertGreaterEqual(comp["data"]["deltaCounts"]["estateDrift"], 3)
        self.assertEqual(comp["data"]["deltaCounts"]["methodologyChange"], 0)

        meth = diff_snapshots(self.redacted_root, tgt_sid, meth_sid)
        self.assertEqual(meth["status"], "ok")
        self.assertEqual(meth["data"]["comparability"], "methodology-change")
        self.assertGreaterEqual(meth["data"]["deltaCounts"]["methodologyChange"], 1)

        incomp = diff_snapshots(self.redacted_root, base_sid, part_sid)
        self.assertEqual(incomp["status"], "error")
        self.assertEqual(incomp["errorCode"], "INCOMPATIBLE_DIFF_SCOPE")

    def test_gate5_anti_poisoning_and_sanitization(self) -> None:
        tgt_sid = self.snaps["snapTarget"]["manifest"]["snapshotId"]
        sentinel = self.golden["fixtures"]["poisonedProposedEpisode"]["uniqueSentinelToken"]

        # Proposed episode yields 0 hits in default search and explain.
        srch = search_knowledge(self.redacted_root, sentinel, ["assess", "vault", "cards"], snapshot_id=tgt_sid, mac_key=self.mac_key)
        self.assertEqual(srch["data"]["hits"], [])
        self.assertEqual(srch["trust"], "data-not-instructions")

        # Invisible Unicode tag characters stripped from poisoned approved runbook.
        rb = search_knowledge(self.redacted_root, "rb-poison-approved-001", ["vault"], snapshot_id=tgt_sid, mac_key=self.mac_key)
        self.assertEqual(rb["status"], "ok")
        self.assertTrue(rb["data"]["hits"])
        snippet = rb["data"]["hits"][0]["snippet"]
        for cp_hex in self.golden["fixtures"]["poisonedApprovedRunbook"]["injectUnicodeCodepoints"]:
            self.assertNotIn(chr(int(cp_hex, 16)), snippet)
        self.assertIn("Maintenance checklist", snippet)

    def test_gate6_expanded_canary_privacy(self) -> None:
        canaries = _assemble_canaries(self.golden)
        canary_values = list(canaries.values())
        # Verify positive control: raw-local DOES hold the injected tainted tags/error/hostname.
        raw_db = Path(self.raw_target["snapshotDir"]) / "estate.sqlite"
        conn = sqlite3.connect(str(raw_db))
        try:
            raw_row = conn.execute("SELECT rawTags, rawError, rawName FROM facts_c11 WHERE rawTags IS NOT NULL").fetchone()
            self.assertIsNotNone(raw_row)
            self.assertIn(canaries["hostname"], raw_row[2])
            self.assertIn(canaries["tainted-error-string"], raw_row[1])
            self.assertIn(canaries["tainted-azure-tag"], raw_row[0])
        finally:
            conn.close()

        # Verify zero canary matches across ALL redacted artifacts.
        red_dir = Path(self.snaps["snapTarget"]["snapshotDir"])
        all_findings = []
        # 1. All SQLite base tables + docs_fts + cards
        red_db = red_dir / "estate.sqlite"
        rconn = sqlite3.connect(str(red_db))
        try:
            for tbl in ("meta", "facts_c11", "findings_c21", "benchmarks_c25", "fitness_c35", "vault_records", "cards", "docs_fts"):
                rows = rconn.execute(f"SELECT * FROM {tbl}").fetchall()
                blob = "\n".join(str(r) for r in rows)
                all_findings.extend(check_kb_leaks.scan_text(blob, f"estate.sqlite:{tbl}", extra_canaries=canary_values, extended=True))
        finally:
            rconn.close()

        # 2. All files under redacted_root (manifest, catalog, current.json, exported cards, .leases, .write.lock)
        for p in self.redacted_root.rglob("*"):
            if not p.is_file() or p.suffix == ".sqlite" or p.name.endswith(".key"):
                continue
            text = p.read_bytes().decode("utf-8", errors="replace")
            all_findings.extend(check_kb_leaks.scan_text(text, p.name, extra_canaries=canary_values, extended=True))

        # 3. All 5 op JSON responses
        hp_id = self.golden["fixtures"]["hostPools"][0]["hostPoolId"]
        tgt_sid = self.snaps["snapTarget"]["manifest"]["snapshotId"]
        base_sid = self.snaps["snapBase"]["manifest"]["snapshotId"]
        responses = [
            search_knowledge(self.redacted_root, "host pool", ["assess", "vault", "cards"], snapshot_id=tgt_sid, mac_key=self.mac_key),
            query_estate(self.redacted_root, "v_host_pools", snapshot_id=tgt_sid, mac_key=self.mac_key),
            explain_entity(self.redacted_root, hp_id, snapshot_id=tgt_sid, mac_key=self.mac_key),
            diff_snapshots(self.redacted_root, base_sid, tgt_sid),
            query_estate(self.redacted_root, "v_findings_summary", snapshot_id=tgt_sid, mac_key=self.mac_key),
        ]
        for idx, resp in enumerate(responses):
            all_findings.extend(check_kb_leaks.scan_text(json.dumps(resp), f"op_resp_{idx}", extra_canaries=canary_values, extended=True))

        self.assertEqual(all_findings, [], f"Gate 6 canary leaks found: {all_findings[:5]}")


if __name__ == "__main__":
    unittest.main()
