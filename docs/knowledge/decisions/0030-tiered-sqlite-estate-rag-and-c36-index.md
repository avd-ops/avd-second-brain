---
status: proposed
date: 2026-12-22
decision-makers: [maintainers]
---

# 0030. Tiered SQLite-first estate RAG implementing contract C36 (avd-estate-index/v1)

## Context and Problem Statement

`avd-ops` produces both pinned methodology (`avd-assess`) and per-estate operational artifacts (`C11`, `C21`, `C25`, `C27`, `C34`, `C35`, plus vault `C18` lifecycle records and RAID items). Engineers and agents (`avd-swarm`, `avd-current-state`, `avd-benchmark`) need local, CPU-only retrieval across both layers without a GPU, a background server daemon, or sacrificing deterministic checks or tenant privacy. Pure vector RAG over raw JSON dumps fails exact counts, filters, and snapshot diffs, and unreviewed agent notes risk poisoning ground truth. How should the family standardize the estate index contract and runtime?

## Considered Options

- **Option 1:** Tiered SQLite-first engine in `avd-second-brain` implementing `avd-assess` C36 (Tier 0 Python stdlib `sqlite3` + `FTS5` + preaggregated SQL views + JSON card metadata + release-time generated stdlib validators; optional Tier 1 pinned/offline `sqlite-vec` + `FastEmbed` ONNX or read-only redacted `qmd` MCP over exported Estate Cards).
- **Option 2:** Put the indexing engine directly inside `avd-assess`.
- **Option 3:** Pure vector DB, `DuckDB`-only, or `Qdrant` server stack.
- **Option 4:** Convention-only documentation without a formal contract.

## Decision Outcome

Chosen option: "Option 1", because it preserves `avd-assess`'s tool-free and estate-data-free boundary, keeps deterministic checks and canonical outputs fail-open, avoids GPU/daemon/external-runtime dependencies in Tier 0, enforces OS-isolated `redacted`-only defaults with built-in C15 default-deny and git-blob provenance, and gives `avd-swarm` and other consumers one versioned contract (`C36`).

### Consequences

- Good, because each estate snapshot is an immutable, OS-isolated SQLite file (`meta.privacyMode` stamped) backed by an external non-circular manifest, publication state machine, default-deny authorizer, structured filter AST, server-tokenized FTS5 queries, and 5 typed CLI/MCP operations.
- Good, because Tier 0 targets zero-install portability (including Azure Cloud Shell as a conditional portability target once the FTS5, persistence, quota, and atomic-rename preflight passes).
- Good, because scoped refresh metadata, table-plan billing guards, request budgets, and dual count+capacity retention prevent silent partial-diff corruption and runaway storage/query costs.
- Bad, because maintaining Tier 0 (stdlib) plus optional Tier 1 (pinned ONNX/`qmd`) increases test matrix surface, and release-time generated stdlib validators must stay in lockstep with `avd-assess` JSON Schemas.
- Bad, because snapshot-first design means right-now Azure operational state requires a separate live read-only ARG/KQL call.

## More Information

- Full spec: `docs/estate-rag-spec.md`.
- Phase sequence: Phase 1a (this ADR + spec) -> Phase 1b (`avd-assess` C36 schemas & golden evals) -> Phase 2 (`avd-second-brain` Tier 0 engine) -> Phase 3 (`avd-swarm`, `avd-current-state`, `avd-benchmark` fail-open wiring; `avd-remediate` deferred to Phase 3b) -> Phase 4 (optional Tier 1 ONNX/`qmd`).
