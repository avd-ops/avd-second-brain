# AVD Estate RAG Tier 0 Engine (`avd_estate_rag`)

Personal project, not for production, provided as is; not affiliated with the author's employer, Liquidware, ServiceNow or Microsoft.

Zero-dependency Python 3.10+ standard library runtime implementing foundation contract **C36** (`avd-estate-index/v1`, [decision 0030](../docs/knowledge/decisions/0030-tiered-sqlite-estate-rag-and-c36-index.md), [design spec](../docs/estate-rag-spec.md)).

## Components

- `avd_estate_rag/security.py`: universal Unicode sanitizer (NFKC, strips `Cc`/`Cf`/`Co`/`Cs` and tag chars `U+E0000-E007F`), ID/path/symlink/reparse/hardlink/ADS hardening, OS-isolated `.privacy-mode` sentinel roots, `raw-local` ACL-restricted unlock token check, built-in C15 field-level allowlist lookup, keyed HMAC-SHA-256 pseudonymization, and MAC'd `current.json` pointer verification.
- `avd_estate_rag/storage.py`: hardened read-only immutable SQLite open with default-deny `set_authorizer` and `setlimit`, advisory `.write.lock`, UUID-only TTL-capped reader leases, `catalog.sqlite`, dual count+capacity `prune` (honoring decision 0016 last-copy protection), and Cloud Shell preflight probes.
- `avd_estate_rag/cards.py`: deterministic canonical Estate Card generator with non-circular `metadata_sha256` and `body_sha256` digests.
- `avd_estate_rag/indexer.py`: single-read snapshot builder (`staging` -> `sealed` -> `published`), git-blob provenance tagger, preaggregated views (`v_host_pools`, `v_findings_summary`, `v_benchmarks_latest`, `v_fitness_outcomes`, `v_raid_open`), and budgeted deterministic `refresh`.
- `avd_estate_rag/query.py`: 5 typed operations (`search_knowledge`, `query_estate`, `explain_entity`, `diff_snapshots`, `check_index`) with server-tokenized FTS5 literals, strict filter AST compilation, bounded linear fallback (`--allow-linear-fallback`), `16 KB` request / `64 KB` response caps, and `5,000 ms` deadlines.
- `avd_estate_rag/mcp_server.py`: locked `redacted`-only stdio MCP JSON-RPC 2.0 server exposing zero escalation arguments.
- `avd_estate_rag/tier1_supply_chain.py`: Phase 4 supply-chain pin manifest verifier (`tier1/tier1-pins.json`), SHA-256 offline artifact verifier, and forced-offline subprocess env guards.
- `avd_estate_rag/tier1_vec.py`: optional `vec.sqlite` sidecar (dedicated connection, never enabling extensions on `estate.sqlite`), generalized `(doc_kind, doc_id, chunk_id, content_sha256, embedding_config_sha256)` key, orphan pruning, and killable bounded subprocess embedder.
- `avd_estate_rag/tier1_qmd.py`: sentinel-verified, symlink-free, `rerank=False` default `qmd` bridge with universal sanitization on every hit.
- `avd_estate_rag/tier1_hybrid.py`: deterministic weighted Reciprocal Rank Fusion (`rrf_fuse`) combining lexical and semantic hit lists.
- `avd_estate_rag/_c36_validators.py`: byte-identical vendored copy of `avd-assess`'s generated stdlib validator module.

## CLI and MCP Usage

```bash
# Inspect index health, freshness, lineage, and Cloud Shell preflight
PYTHONPATH=estate_rag python3 -m avd_estate_rag --root /path/to/redacted check

# Search pinned knowledge, approved vault blobs, and Estate Cards
PYTHONPATH=estate_rag python3 -m avd_estate_rag --root /path/to/redacted search "depth-first scaling plan"

# Query an allowlisted preaggregated view with a structured filter AST
PYTHONPATH=estate_rag python3 -m avd_estate_rag --root /path/to/redacted query v_host_pools --filters '{"column":"poolType","op":"eq","value":"pooled"}'

# Start the locked redacted-only stdio MCP server
PYTHONPATH=estate_rag python3 -m avd_estate_rag --root /path/to/redacted serve-mcp

# Run the stdlib Python leak check (Cloud Shell parity with scripts/Test-KbLeaks.ps1)
python3 scripts/check_kb_leaks.py
```

## Verification

```bash
python3 -m unittest discover -s estate_rag/tests -v
python3 scripts/check_kb_leaks.py
```
