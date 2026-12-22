# AVD Estate RAG: Design Specification & Proposed MADR

- **Status:** `proposed` (design spec & MADR draft — commit-ready for Phase 1a; no repo code written yet)
- **Date:** 2026-12-22
- **Target contract:** `avd-assess` foundation contract **C36** (`avd-estate-index/v1`, `schemaVersion: "1.0.0"`)
- **Target decision record:** `avd-second-brain` **Decision 0030** (MADR 4 — follows `0029-open-source-hub-nva-lab-option.md`; distinct from `avd-ops` ADR `0053`)
- **Primary consumers:** `avd-swarm`, interactive MCP agents (`avd-remediate` deferred to Phase 3b / post-v1)
- **Primary feeders:** `avd-current-state`, `avd-benchmark`, `avd-second-brain` (vault), `avd-assess` (pinned bundle)

> [!NOTE]
> All identifiers, schemas, and examples in this document are public-safe placeholders (`<estate-id>`, `<snapshot-id>`, `<commit-sha>`). No tenant IDs, real resource names, credentials, or private paths are included.

## 1. Executive Summary

`avd-ops` needs a way for engineers and agents — especially `avd-swarm`, `avd-current-state`, and `avd-benchmark` — to ask questions across **both** the public methodology (`avd-assess`) **and** a specific estate's observed state, benchmarks, decisions, and RAID records **without requiring a GPU, a running vector database daemon, or giving up deterministic verification**.

Pure vector RAG fails on Azure estate data because top-K chunk retrieval silently drops rows and breaks exact counts, filters, and diffs. This design instead splits retrieval across **three complementary layers** behind one contract (**C36**, `avd-estate-index/v1`):

1. **Pinned Knowledge Layer:** `avd-assess` bundle (`index.json`, `map.json`, `method.json`, `references/`, `observations/`, `gaps/`) plus human-merged estate vault Markdown (`C18` lifecycle/why records, RAID log, runbooks).
2. **Structured Estate Store:** Immutable, timestamped offline snapshots of schema-validated contracts (`C11`, `C21`, `C25`, `C27`, `C34`, `C35`) loaded into **read-only SQLite preaggregated views** — never chunked as prose vectors. Right-now Azure operational state stays on live read-only ARG/KQL tools used *alongside* the index.
3. **Generated Estate Cards:** Deterministic, canonical summaries (one per host pool, workspace, assessment run, benchmark run, and snapshot diff) with **JSON metadata blocks** linking structured IDs to `avd-assess` dimensions, `ref:`/`obs:` claims, and vault `C18`/RAID records. Stored in SQLite by default and materialized to disk only when `--export-cards` or `tier-1-qmd` is enabled.

Everything runs **CPU-only** in two tiers: a zero-install **Tier 0** engine (Python 3.10+ stdlib `sqlite3` + `FTS5` BM25 + preaggregated SQL views + release-time generated stdlib contract validators — conditional Cloud Shell portability target pending preflight) and an optional **Tier 1** semantic hybrid layer (`sqlite-vec` + `FastEmbed` `int8` ONNX via pinned/hashed `uv` lockfile, or read-only `qmd` MCP pointed at exported `redacted` Estate Cards plus the public `avd-assess` bundle).

## 2. Locked Design Decisions

| # | Branch | Locked Decision | Rationale | Rejected Alternatives |
|---|---|---|---|---|
| 1 | **Repo ownership** | **Split contract vs. engine:** `avd-assess` owns **C36** (`avd-estate-index/v1`), JSON Schemas, canonical Estate Card spec, and golden evals (stays tool-free). `avd-second-brain` owns the indexing & query runtime (CLI + stdio MCP) over the private estate vault + pinned `avd-assess` bundle. | Preserves `avd-assess`'s strict "no tools, no estate data" boundary and keeps estate-specific indexing beside the vault that already stores estate packages and `C18`/RAID records. | Putting engine code in `avd-assess`; creating a new `avd-rag` repo; pure convention-only docs with zero schema/contract. |
| 2 | **Feed vs. consume & fail-open** | Existing contracts feed the index; RAG **never** alters deterministic checks, measurements, or verdicts. `avd-swarm` and MCP agents are primary v1 consumers (`avd-remediate` deferred to Phase 3b); `avd-current-state` and `avd-benchmark` optionally query it (fail-open) only for separate narrative context, baseline comparison, or historical drift explanations. | Respects `avd-assess/contracts/README.md` fail-open rules: canonical deterministic output projections remain byte-for-byte identical regardless of index state. | Strict one-way feeding; letting RAG influence deterministic verdicts or machine-readable core fields. |
| 3 | **Live Azure vs. offline** | **Snapshot-first + scoped live refresh + live drill-down:** index builds only from immutable, timestamped offline artifacts stamped with `collectionScope`, `coverage`, and `collectionStatus`. "Live in Azure" = (a) deterministic rate-limited `refresh` pulling a scoped snapshot through the full C15/sanitization/state-machine pipeline, and (b) live read-only ARG/KQL tools run *alongside* RAG for right-now state. | Deterministic collection never routes through an LLM; supports air-gapped use, sovereign clouds, reproducible debugging, and safe comparability checks on diffs. | Offline-only with no refresh orchestration; always-on background polling daemon; promoting partial snapshots as estate-wide replacements. |
| 4 | **CPU-only storage & retrieval** | **Tiered SQLite-first engine:** Tier 0 = Python stdlib `sqlite3` + `FTS5` BM25 + preaggregated SQL views + JSON card metadata + generated stdlib validators (no `jsonschema`/PyYAML runtime dep). Tier 1 (optional local workstation) = pinned/hashed `sqlite-vec` + `FastEmbed` `int8` ONNX (offline model cache), **or** read-only `qmd` MCP over exported `redacted` Estate Cards (`rerank: false` default on CPU), fused via RRF. | Single portable file, zero daemon, zero GPU, truly zero-install on Python stdlib while allowing strong semantic hybrid recall on laptops. | Requiring PyYAML/`jsonschema` in Tier 0; DuckDB+ONNX only; Qdrant server. |
| 5 | **Privacy & redaction boundary** | **OS-isolated dual-mode privacy gate:** engine derives `sourcePrivacyClass` from a built-in field-level C15 map (**default-deny free text** in `redacted`). Default stdio MCP server is **`redacted`-only** (no callable `privacy_mode` or `include_proposed` escalation). `raw-local` lives under a **separate OS-ACL'd parent directory** (never a sibling under `<index-root>`) gated by an ACL-restricted token file (not a bare env var). | Prevents prompt-injected or cloud-hosted agents from escalating to raw tenant names while still letting authorized operators troubleshoot locally. | Sibling mode dirs; bare env-var gate; callable `privacy_mode` on default MCP; "strip or scrub" free text. |
| 6 | **Feed & write-back trust tiers** | **Three-tier provenance (anti-poisoning):** `observed` (deterministic schema-validated contract artifacts from trusted pipelines + diffs), `approved` (human-merged vault `C18`, RAID, runbooks, `avd-assess` pins read from pinned git commit blobs), `proposed` (unreviewed `avd-swarm` episodes/hypotheses, **excluded by default** across all ops, views, & cards). Anything not positively proven `approved`/`observed` defaults to `proposed`. | Prevents agent self-poisoning and enforces "models propose, people approve." | Trusting card metadata or working-tree branch name; auto-indexing unreviewed agent notes; banning agent notes. |
| 7 | **Query surface & interface** | **Shared CLI (JSON stdout) + thin stdio MCP server** exposing **5 typed operations:** `search_knowledge`, `query_estate`, `explain_entity`, `diff_snapshots`, `check_index` — discriminated envelopes, strict structured filter AST, server-tokenized FTS5 queries, default-deny `set_authorizer`, strict ID/path/URI hardening, pinned pagination, 64 KB UTF-8 envelope caps across all 5 ops, and cooperative + subprocess-enforced 5,000 ms deadlines. | One contract serves scripted PowerShell/Python callers and LLM agents safely with deterministic error handling. | Raw `search_text` + arbitrary `query_sql`; raw FTS5 `MATCH`; MCP-only; HTTP sidecar daemon. |
| 8 | **v1 scope & sequencing** | **Spec & MADR first (this doc), no code yet.** Decision `0030` merges before finalizing C36 schemas & evals. v1 covers pinned `avd-assess` bundle + `C11` + `C21` + `C25` + `C35` + vault `C18`/RAID on Tier 0 SQLite/FTS5 + Estate Cards + golden evals. `avd-remediate` is Phase 3b; Tier 1 ONNX/`qmd` is Phase 4 behind explicit recall/RSS/latency/supply-chain gates. | Locks architecture and decision record before cross-repo contracts harden; decouples Phase 2 engine gates from Phase 3 consumer gates. | Merging C36 before Decision `0030`; bundling all contracts + Tier 1 into v1; coupling Phase 2 exit to Phase 3 deliverables. |

## 3. Architecture Overview

```mermaid
flowchart LR
    subgraph Sources["Immutable Offline Inputs & Feeders"]
        A["avd-assess pinned bundle (C20, refs, obs, gaps)"]
        CS["avd-current-state snapshots (C11, C21, C27, C34)"]
        BM["avd-benchmark results (C25)"]
        SWF["avd-swarm outcomes (C35: pipeline-verified) & episodes (proposed)"]
        VT["Estate Vault git blobs (C18 why, RAID, runbooks: approved)"]
    end

    subgraph Engine["avd-second-brain Local Index Engine (C36)"]
        ING["Single-Read Ingest + Stdlib Validators + Built-In C15 Allowlist + Git/Blob Provenance"]
        CARDS["Canonical Estate Card Generator (JSON metadata + NFKC/stripped/JSON-escaped)"]
        T0["Tier 0: Isolated Mode+Snapshot SQLite + External Catalog/Manifest (FTS5 + Views)"]
        T1["Tier 1 Optional: Pinned sqlite-vec + Offline ONNX or RO Redacted qmd MCP"]
        API["5-Op Interface: CLI (JSON stdout) + Redacted-Only Default MCP"]
    end

    subgraph Live["Live Azure (Separate Tool Path)"]
        AZ["Read-Only ARG / Log Analytics (Allowed Table Plans, Budgeted)"]
        REF["Scoped Deterministic Refresh (C15 Gate + State Machine + Lock + Budgets)"]
    end

    subgraph Consumers["Consumers (Fail-Open)"]
        SW["avd-swarm (Primary v1)"]
        REP["avd-current-state & avd-benchmark (Separate Narrative Field Only)"]
        AGT["Interactive IDE / Operator Agents"]
    end

    A --> ING
    CS --> ING
    BM --> ING
    SWF --> ING
    VT --> ING
    REF -->|"Writes sealed timestamped snapshot"| CS
    AZ -.->|"Right-now operational state (never mutates DB)"| SW
    AZ -.->|"Right-now drill-down"| AGT

    ING --> T0
    ING --> CARDS
    CARDS --> T0
    CARDS -.->|"RO redacted exported cards only (sentinel-verified)"| T1
    T0 --> API
    T1 -.->|"RRF hybrid fusion (sanitized)"| API

    API --> SW
    API -.->|"Fail-open enrichment only"| REP
    API --> AGT
```

## 4. Repo Boundaries & Consumer Matrix

| Repo | Role | Produces / Feeds | Consumes (via C36) | Determinism & Boundary Rule |
|---|---|---|---|---|
| **`avd-assess`** | Standard & contract authority | `C36` schemas (manifest, response, card, views), canonical card spec, built-in C15 field allowlist, `evals/estate-rag-golden.json`, pinned `C20` bundle | Nothing (no runtime calls) | Strictly **no tools, no estate data**. |
| **`avd-second-brain`** | Runtime engine & vault owner | OS-isolated SQLite DB (`meta.privacyMode` stamped), external `manifest.json` + `catalog.sqlite`, optional exported cards, CLI + redacted-default stdio MCP server, `C18`/RAID blobs (`approved`) | `avd-assess` pinned bundle, estate contract artifacts | Enforces profile-locked `privacyMode`, built-in C15 default-deny, single-read ingest, git-blob provenance, default-deny authorizer, and publication state machine. |
| **`avd-current-state`** | Signal engine | `C11` facts, `C21` assessments, `C27` measured usage, `C34` security posture (`observed`) | Optional fail-open enrichment in a **separate narrative artifact/field** | Canonical deterministic output projection (verdicts, findings, counts, machine reports) **never** reads RAG output. |
| **`avd-benchmark`** | Benchmark engine | `C25` synthetic/observational benchmark results (`observed`) | Optional fail-open lookup of prior baselines & `avd-assess` target context in separate narrative field | Measurements and pass/fail scoring stay strictly deterministic. |
| **`avd-swarm`** | Governed action & triage agents | `C35` fitness outcomes (`observed` only when produced by a verified deterministic pipeline; else `proposed`), unreviewed episodes (`proposed`) | Primary v1 consumer of all 5 C36 ops (default MCP is `redacted`-only, `include_proposed` unavailable) | Must use budgeted live read-only ARG/KQL for right-now state before any action gate; stale or partial snapshots never authorize writes. |
| **`avd-remediate`** | Remediation planner/executor | Remediation plan linkage (`C24` optional future slice) | **Deferred post-v1 consumer (Phase 3b)** | Policy/approval gates stay deterministic outside RAG. |
| **`avd-landing-zone`** (maintenance) | Parameter reference / legacy IaC | Landing zone parameter keys cited in `dimensions.yaml` | None required | No changes required for v1. |

## 5. Draft Foundation Contract C36 (`avd-estate-index/v1`)

Per `avd-assess/contracts/README.md`, C36 uses JSON Schema Draft 2020-12 (validated in CI via `jsonschema`) and sets `additionalProperties: false` on fixed records:

- **Zero-install stdlib validation (no `jsonschema`/PyYAML runtime dep):** Because Python's standard library provides neither a Draft 2020-12 validator nor a general YAML parser, `avd-assess` releases bundle **small, contract-specific stdlib Python validator modules** verified against the authoritative JSON Schemas in CI, and Estate Cards use canonical **JSON metadata blocks** instead of YAML frontmatter.
- **Additive-only minor-version policy (`1.y` -> `1.z`, `z > y`):**
  - `schema` stays `"avd-estate-index/v1"` across all `1.x` releases; `schemaVersion` follows strict SemVer without leading zeroes or prerelease/build tags (`^1\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$`).
  - Within major version `1`, required fields, existing property meanings, existing enum values, and validation semantics are **frozen**.
  - All backward-compatible additive data goes strictly inside **`extensions.<namespace>`** (capped at **`8 KB`** serialized UTF-8, **never** rendered verbatim into LLM prose, and passed through the `redacted` field allowlist/sanitizer). Readers never strip unknown top-level keys to force validation; an unknown required capability or major `v2+` manifest **fails open** (`INCOMPATIBLE_SCHEMA_VERSION`).
- **Phase 1b schema set (`avd-assess/contracts/schemas/`):**
  1. `estate-index.schema.json` (`avd-estate-index/v1` external manifest — below)
  2. `estate-index-response.schema.json` (`avd-estate-index-response/v1` discriminated `ok` / `degraded` / `error` envelopes + fixed `errorCode`-to-message template map + per-op request/response schemas)
  3. `estate-card.schema.json` (`avd-estate-card/v1` JSON metadata header & section provenance)
  4. `estate-views.schema.json` (allowlisted preaggregated view names, column types, allowed filter ops, null/empty behavior, `snapshot_id` semantics, and **per-contract built-in C15 field allowlist**)

### 5.1 External Index Manifest Schema (`schemas/estate-index.schema.json`)

> [!IMPORTANT]
> **Non-circular hashing:** `dbSha256`, `dbSizeBytes`, and `totalFootprintBytes` live **exclusively** in external `manifest.json` and `current.json` — **never** inside SQLite's `meta` table. `estate.sqlite` is finalized, checkpointed (`PRAGMA journal_mode=DELETE`, closed cleanly), and hashed strictly after the last write. `dbSha256` is re-verified against `current.json` on first open per process.

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$id": "https://assess.avd-ops.dev/schemas/avd-estate-index/v1.json",
  "title": "avd-estate-index/v1: external manifest for a sealed snapshot-built AVD estate index",
  "description": "Foundation contract (C36) stored externally beside estate.sqlite. Excludes self-referential fields from SQLite meta.",
  "type": "object",
  "required": [
    "schema",
    "schemaVersion",
    "estateId",
    "snapshotId",
    "generatedUtc",
    "emptyIndex",
    "collectionScope",
    "coverage",
    "collectionStatus",
    "engineTier",
    "privacyMode",
    "assessPin",
    "sources",
    "inventoryProvenanceCounts",
    "defaultVisibleProvenanceCounts",
    "cardCount",
    "cardsExported",
    "dbSha256",
    "dbSizeBytes",
    "totalFootprintBytes"
  ],
  "additionalProperties": false,
  "$defs": {
    "utc": {
      "type": "string",
      "format": "date-time",
      "pattern": "^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$",
      "description": "Must also pass calendar-aware UTC parsing (rejects impossible dates such as 2026-99-99)."
    },
    "sha256": {
      "type": "string",
      "pattern": "^[a-f0-9]{64}$"
    },
    "privacyMode": {
      "enum": ["redacted", "raw-local"]
    },
    "sourcePrivacyClass": {
      "enum": ["public", "pseudonymized-c11", "restricted-raw"],
      "description": "Derived by the engine from its built-in versioned field-level C15 map (never trusted from feeder-supplied metadata). public + pseudonymized-c11 fields are eligible for redacted mode; restricted-raw is strictly raw-local."
    },
    "provenanceTier": {
      "enum": ["observed", "approved", "proposed"]
    },
    "assessPin": {
      "type": "object",
      "required": ["commit", "datapackageSha256"],
      "additionalProperties": false,
      "properties": {
        "commit": { "type": "string", "pattern": "^[a-f0-9]{40}$" },
        "tag": { "type": "string", "maxLength": 64 },
        "datapackageSha256": { "$ref": "#/$defs/sha256" }
      }
    },
    "collectionScope": {
      "type": "object",
      "required": ["kind", "targetIds"],
      "additionalProperties": false,
      "properties": {
        "kind": { "enum": ["estate", "subscription", "resource-group", "host-pool"] },
        "targetIds": {
          "type": "array",
          "minItems": 1,
          "maxItems": 200,
          "items": { "type": "string", "pattern": "^[a-z]{2,4}-[a-f0-9]{16}$" },
          "description": "Keyed pseudonyms (>=64-bit HMAC-SHA-256) in redacted mode; GUIDs and raw names rejected."
        }
      }
    },
    "tier1Config": {
      "type": "object",
      "required": [
        "modelId",
        "modelRevision",
        "artifactSha256",
        "dimensions",
        "tokenizerRevision",
        "distanceMetric",
        "chunkingVersion",
        "embeddingConfigSha256"
      ],
      "additionalProperties": false,
      "properties": {
        "modelId": { "type": "string", "minLength": 1, "maxLength": 128 },
        "modelRevision": { "type": "string", "minLength": 1, "maxLength": 64 },
        "artifactSha256": { "$ref": "#/$defs/sha256" },
        "dimensions": { "type": "integer", "minimum": 1, "maximum": 8192 },
        "tokenizerRevision": { "type": "string", "minLength": 1, "maxLength": 64 },
        "distanceMetric": { "enum": ["cosine", "dot", "l2"] },
        "chunkingVersion": { "type": "string", "pattern": "^(0|[1-9][0-9]*)\\.(0|[1-9][0-9]*)\\.(0|[1-9][0-9]*)$" },
        "embeddingConfigSha256": { "$ref": "#/$defs/sha256" }
      }
    },
    "sourceEntry": {
      "type": "object",
      "required": [
        "contract",
        "schemaVersion",
        "provenance",
        "sourcePrivacyClass",
        "sha256",
        "capturedUtc",
        "completeness",
        "recordCount"
      ],
      "additionalProperties": false,
      "properties": {
        "contract": {
          "type": "string",
          "pattern": "^(C[0-9]{1,3}|vault-[a-z0-9-]+|avd-assess-bundle)$"
        },
        "schemaVersion": { "type": "string", "minLength": 1, "maxLength": 64 },
        "provenance": { "$ref": "#/$defs/provenanceTier" },
        "sourcePrivacyClass": { "$ref": "#/$defs/sourcePrivacyClass" },
        "sha256": { "$ref": "#/$defs/sha256" },
        "capturedUtc": { "$ref": "#/$defs/utc" },
        "windowStartUtc": { "$ref": "#/$defs/utc" },
        "windowEndUtc": { "$ref": "#/$defs/utc" },
        "completeness": { "enum": ["complete", "truncated", "partial-scope"] },
        "recordCount": { "type": "integer", "minimum": 0 }
      }
    }
  },
  "properties": {
    "schema": { "const": "avd-estate-index/v1" },
    "schemaVersion": { "type": "string", "pattern": "^1\\.(0|[1-9][0-9]*)\\.(0|[1-9][0-9]*)$" },
    "estateId": {
      "type": "string",
      "pattern": "^est-[a-f0-9]{16}$",
      "description": "Keyed pseudonym (>=64-bit HMAC-SHA-256) in redacted mode; never a customer/employer slug."
    },
    "snapshotId": {
      "type": "string",
      "pattern": "^[0-9]{8}T[0-9]{6}Z-[a-f0-9]{12}$",
      "description": "Calendar-valid UTC timestamp plus 12-hex generation suffix for uniqueness/idempotency (NOT an integrity control — integrity binds to dbSha256 + signed/MACed current.json)."
    },
    "parentSnapshotId": {
      "type": "string",
      "pattern": "^[0-9]{8}T[0-9]{6}Z-[a-f0-9]{12}$"
    },
    "generatedUtc": { "$ref": "#/$defs/utc" },
    "emptyIndex": { "type": "boolean" },
    "collectionScope": { "$ref": "#/$defs/collectionScope" },
    "coverage": { "enum": ["complete", "partial"] },
    "collectionStatus": { "enum": ["complete", "truncated", "incomplete"] },
    "engineTier": { "enum": ["tier-0-fts5", "tier-0-linear", "tier-1-onnx-vec", "tier-1-qmd"] },
    "tier1Config": { "$ref": "#/$defs/tier1Config" },
    "privacyMode": { "$ref": "#/$defs/privacyMode" },
    "assessPin": { "$ref": "#/$defs/assessPin" },
    "sources": { "type": "array", "items": { "$ref": "#/$defs/sourceEntry" } },
    "inventoryProvenanceCounts": {
      "type": "object",
      "required": ["observed", "approved", "proposed"],
      "additionalProperties": false,
      "properties": {
        "observed": { "type": "integer", "minimum": 0 },
        "approved": { "type": "integer", "minimum": 0 },
        "proposed": { "type": "integer", "minimum": 0 }
      }
    },
    "defaultVisibleProvenanceCounts": {
      "type": "object",
      "required": ["observed", "approved"],
      "additionalProperties": false,
      "properties": {
        "observed": { "type": "integer", "minimum": 0 },
        "approved": { "type": "integer", "minimum": 0 }
      }
    },
    "cardCount": { "type": "integer", "minimum": 0 },
    "cardsExported": { "type": "boolean" },
    "dbSha256": { "$ref": "#/$defs/sha256" },
    "dbSizeBytes": { "type": "integer", "minimum": 1 },
    "totalFootprintBytes": { "type": "integer", "minimum": 1 },
    "extensions": { "type": "object", "additionalProperties": true }
  },
  "allOf": [
    {
      "if": { "properties": { "engineTier": { "enum": ["tier-1-onnx-vec", "tier-1-qmd"] } } },
      "then": { "required": ["tier1Config"] }
    },
    {
      "if": { "properties": { "emptyIndex": { "const": false } } },
      "then": { "properties": { "sources": { "minItems": 1 } } }
    },
    {
      "if": { "properties": { "emptyIndex": { "const": true } } },
      "then": {
        "properties": {
          "sources": { "maxItems": 0 },
          "cardCount": { "const": 0 },
          "inventoryProvenanceCounts": {
            "properties": {
              "observed": { "const": 0 },
              "approved": { "const": 0 },
              "proposed": { "const": 0 }
            }
          }
        }
      }
    }
  ]
}
```

**Additional application-level cross-field invariants enforced by the stdlib validator:**
- `sum(sources[].recordCount) == sum(inventoryProvenanceCounts.*)`.
- `defaultVisibleProvenanceCounts.observed == inventoryProvenanceCounts.observed` and `defaultVisibleProvenanceCounts.approved == inventoryProvenanceCounts.approved`.
- `totalFootprintBytes >= dbSizeBytes` (sum of `estate.sqlite`, `manifest.json`, and any exported `cards/` under that snapshot directory; excludes shared `vec.sqlite` and model caches, reported separately by `check_index`).
- `snapshotId` timestamp and `generatedUtc` must pass Python `datetime.strptime(..., ...)` calendar validation.
- If `collectionStatus != "complete"` or `coverage != "complete"`, the snapshot **cannot** replace a `complete` estate-wide baseline as the default `current.json` pointer.
- In `redacted` builds, reject any non-pseudonym `targetIds` or `estateId`, reject any `sourcePrivacyClass == "restricted-raw"` record, and enforce the built-in field-level C15 allowlist (dropping unknown fields rather than passing them through).
- `extensions` serialized UTF-8 size must not exceed `8 KB`.

### 5.2 Canonical Estate Card Format & Universal Text Sanitizer

Cards are stored inside SQLite (`cards.body_md`) by default. When `--export-cards` or `tier-1-qmd` is enabled, cards are materialized strictly under:

`<redacted-root>/snapshots/<snapshot-id>/cards/<card-type>/<entity-key>.md` (or `<raw-local-root>/...` for the isolated `raw-local` profile).

**Canonical serialization rules:** UTF-8 (no BOM), LF line endings (`\n`), single trailing newline, JSON metadata serialized with `sort_keys=True, separators=(",", ":")` delimited by `<!-- avd-estate-card-json` / `-->` (no YAML parser required), deterministic numeric precision (2 decimals for durations/percentages), ISO-8601 UTC timestamps, lexicographically sorted linked ID arrays, and separate SHA-256 digests (`metadata_sha256` and `body_sha256`). Filenames disallow reserved Windows names (`CON`, `PRN`, `AUX`, `NUL`, `COM1–9`, `LPT1–9`) and trailing dots/spaces.

**Universal text sanitizer (applies to ALL scopes — Azure metadata, vault Markdown, `avd-assess` docs, and `qmd` outputs):**
1. Normalize text to Unicode **NFKC**.
2. Strip Unicode categories **`Cc`** (control chars), **`Cf`** (format/invisible chars including `U+200B–200F`, `U+2028–2029`, `U+2060–2064`, bidi overrides, and Unicode tag chars `U+E0000–E007F`), **`Co`** (private use), and **`Cs`** (surrogates).
3. Truncate on **code points** after normalization (default snippet max `300` code points / ≤ `300` UTF-8 bytes; raw-local free-text fields max `256` code points).
4. **JSON-encode** every returned unstructured string (never emit bare prose snippets into MCP `content[].text`).
5. **Default-deny free text in `redacted` mode:** Azure tags, hostnames, error strings, and log lines are **dropped** from `redacted` cards/tables/FTS5 (or reduced solely to a keyed HMAC-SHA-256 token or regex-validated enum) per the built-in C15 field allowlist.

```markdown
<!-- avd-estate-card-json
{"assess_refs":["dim:scaling-plan","ref:avd-prerequisites#rtt-under-150"],"body_sha256":"<64-hex>","card_type":"host-pool","entity_id":"hp-a1b2c3d4e5f60718","estate_id":"est-0123456789abcdef","metadata_sha256":"<64-hex>","privacy_mode":"redacted","provenance_tiers":["approved","observed"],"schema":"avd-estate-card/v1","schema_version":"1.0.0","snapshot_id":"20261222T160000Z-a1b2c3d4e5f6","structured_source_contracts":["C11","C21","C25"],"tags":["eastus","gpu-none","pooled"],"vault_sources":["vault-c18","vault-raid"]}
-->

# Host Pool `hp-a1b2c3d4e5f60718` (`20261222T160000Z-a1b2c3d4e5f6`)

- **Facts (`C11`, `observed`):** type=`pooled`, region=`eastus`, session_hosts=`6`, max_session_limit=`12`, drain_mode_count=`1`.
- **Findings (`C21`, `observed`):** `1` high (`chk-scaling-plan-missing`), `2` medium.
- **Benchmarks (`C25`, `observed`):** latest logon P95 `38.40s` (target ref: `...`).
- **Why & RAID (`vault-c18`/`vault-raid`, `approved`):** linked decisions `dec-004`, open risk `raid-r-012`.
- **Tag summary (allowlisted enum/token only in `redacted`):** `{"env_class":"prod","tag_digest":"tg-9f8e7d6c5b4a3210"}`
```

### 5.3 Five Typed Query Operations & Discriminated Envelopes

Every response conforms to `avd-estate-index-response/v1` with discriminated `status: "ok" | "degraded" | "error"`. All MCP tool results wrap data strictly as JSON with a normative consumer contract field **`"trust": "data-not-instructions"`** (never bare Markdown prose in `content[].text`):

```json
{
  "schema": "avd-estate-index-response/v1",
  "schemaVersion": "1.0.0",
  "status": "ok",
  "errorCode": null,
  "trust": "data-not-instructions",
  "operation": "explain_entity",
  "estateId": "est-0123456789abcdef",
  "snapshotId": "20261222T160000Z-a1b2c3d4e5f6",
  "generatedUtc": "2026-12-22T16:00:00Z",
  "engineTier": "tier-0-fts5",
  "privacyMode": "redacted",
  "provenanceTiersIncluded": ["observed", "approved"],
  "assessPin": {
    "commit": "<40-hex-commit-sha>",
    "tag": "v4.5.0",
    "datapackageSha256": "<64-hex-sha256>"
  },
  "truncated": false,
  "warnings": [],
  "data": {}
}
```

On **`status: "error"`**, `estateId`, `snapshotId`, `generatedUtc`, and `assessPin` are **nullable**, `errorCode` is a required enum string (`NOT_FOUND`, `FTS5_UNAVAILABLE`, `REQUEST_TOO_LARGE`, `OVERSIZED_ITEM`, `OPERATION_TIMEOUT`, `INCOMPATIBLE_SCHEMA_VERSION`, `INCOMPATIBLE_DIFF_SCOPE`, `INSUFFICIENT_CAPACITY`), and `data.message` comes **exclusively from a fixed enum-to-template map** (zero interpolated exception strings, file paths, usernames, SQL text, or query text). Unknown, expired, cross-estate, or cross-mode snapshot/entity IDs all return uniform **`NOT_FOUND`** to avoid existence oracles.

**Logging / stderr policy:** In `redacted` profile, `stderr` emits code-only structured lines using the same fixed templates — **no Python tracebacks, no query strings, no filesystem paths**. Raw exception detail is permitted on `stderr` only in `raw-local` with explicit `--verbose`.

**Global query guardrails (CLI and MCP wrappers):**
- **Profile-locked MCP server:** Default stdio MCP server exposes **neither `privacy_mode` nor `include_proposed` arguments**; it always serves `redacted` + `['observed', 'approved']`. `include_proposed` is available only via explicit CLI flag or a separate opt-in server profile (and emits a code-only warning in `warnings[]`).
- **Request & response byte caps:** Max serialized request size **`16 KB`** (`REQUEST_TOO_LARGE`). Max **complete serialized UTF-8 envelope** size **`64 KB`** across **all 5 operations** (incl. envelope fields, warnings, and JSON escaping). If a single row/card exceeds the remaining budget, return `OVERSIZED_ITEM`. Caller (`avd-swarm`) enforces session-level cumulative token/call budgets.
- **Deadline enforcement mechanisms:** Target **`5,000 ms`** monotonic wall-clock deadline per operation: non-blocking lock acquisition polled against the deadline, SQLite `set_progress_handler` constrained to `min(2000, remaining_ms)`, deadline check inside serialization & linear-fallback loops, and Tier 1 ONNX inference executed in a **killable subprocess** with hard timeout. Timeout returns `OPERATION_TIMEOUT` (never partial results as complete).
- **ID & path validation:** `estate_id`, `snapshot_id`, `base_snapshot_id`, `target_snapshot_id`, `entity_id`, and `view` match strict regex allowlists (no `/`, `\`, `..`, `?`, `#`, NUL, or Windows reserved names). Reject UNC (`\\server\share`) and `\\?\` paths for index roots.
- **Deterministic pinned pagination:** Every paginated request binds to an immutable `snapshot_id` (uniform `NOT_FOUND` if expired/absent) and uses deterministic `ORDER BY <sort_key>, <unique_tiebreaker>` with bounded `offset <= 10,000`.

| Operation | Purpose | Key Parameters & Hard Caps | Returned `data` |
|---|---|---|---|
| `search_knowledge` | BM25 (Tier 0) or RRF hybrid (Tier 1) over Estate Cards, vault Markdown, and pinned `avd-assess` docs | `query` (≤ 512 chars, server-tokenized ≤ 16 tokens), `scopes[]` (`assess`\|`vault`\|`cards`), `limit` (default `10`, max `25`) | Ranked hits with `id`, `score`, `provenanceTiers[]`, `snippetProvenance`, `citation`, `snippet` (normalized, stripped, JSON-encoded, ≤ `300` bytes), `line`, `abstentionApplied` |
| `query_estate` | Exact filtering over explicitly named **preaggregated** views (**no raw SQL, no dynamic `GROUP BY`**) | `view` (allowlisted enum), `filters` (strict structured AST, §6.1), `limit` (default `50`, max `200`), `offset` (`0..10000`), `snapshot_id?` | `columns[]`, `rows[]`, `rowCount`, `totalMatching` (matching view rows; `null` if truncated source), `offset`, `truncated`, `snapshotId`, `completeness` |
| `explain_entity` | One-call join uniting structured state, findings, benchmarks, `avd-assess` rules/refs, vault `C18` why, and RAID items | `entity_id`, `section?` (`all`\|`facts`\|`findings`\|`benchmarks`\|`fitness`\|`assessLinks`\|`decisions`\|`raidItems`\|`remediationHints`), `section_limit` (default `20`, max `50`), `offset` (`0..10000`, valid only when `section != "all"`), `snapshot_id?` | Per-section arrays with independent `nextOffset`/`total` metadata (all text sanitized & JSON-encoded) |
| `diff_snapshots` | Compare two immutable snapshots inside the **same** `privacyMode` & `estateId` (provenance filtered **before** diffing) | `base_snapshot_id`, `target_snapshot_id`, `restrict_to_common_scope=false`, `limit` (default `50`, max `200`), `offset` (`0..10000`) | `comparability` (`comparable`\|`methodology-change`\|`measurement-window-change`\|`incomparable`), `baseAssessPin`, `targetAssessPin`, `baseScope`, `targetScope`, delta counts grouped by `estateDrift` vs `methodologyChange`, changed rows + `diffCardId` |
| `check_index` | Health, freshness, lineage (from catalog), pin & integrity check, storage footprint, & environment preflight | `max_age_hours?` (reports both inventory & default-visible counts) | `healthy`, `freshnessStatus` (`fresh`\|`stale`\|`unknown`), `buildAgeHours`, `oldestSourceAgeHours`, `newestSourceAgeHours`, `engineTier`, `privacyMode`, `assessPin`, `inventoryProvenanceCounts`, `defaultVisibleProvenanceCounts`, `dbSizeBytes`, `totalFootprintBytes`, `sharedVecBytes`, `freeDiskBytes`, `snapshotCount`, `retainedLineage[]`, `fts5Available`, `persistenceMode` (`persistent`\|`ephemeral`\|`unknown`), `tier1Available`, `warnings[]` |

**FTS5-unavailable deterministic contract:** If `fts5Available` is `false`, `search_knowledge` returns `status: "error"`, `errorCode: "FTS5_UNAVAILABLE"`. With explicit `--allow-linear-fallback`, it runs a **`casefold()` + `str.find()`** substring scan (**never regex**, zero ReDoS) across **all requested scopes**, ordered by `(scope, doc_id)`, capped at `1,000` documents with per-document monotonic deadline checks, stamping `status: "degraded"`, `engineTier: "tier-0-linear"`, and `coverage: { "scannedDocs": N, "totalDocs": M, "exhaustive": bool }`.

## 6. Tiered CPU-Only Storage & Retrieval Architecture

### 6.1 Tier 0 — Zero-Install Stdlib SQLite (`tier-0-fts5`)

Targets Python 3.10+ standard library only (`sqlite3`, `json`, `hashlib`, `hmac`, `pathlib`, `shutil`, `urllib.parse`, `fcntl`/`msvcrt`) with zero external runtime packages.

**OS-isolated directory layout (NO sibling `raw-local/` inside `<redacted-root>`):**
```text
<redacted-root>/                              # Owner-only perms (0700 / Windows owner ACL)
├── .privacy-mode                             # Sentinel file containing literal "redacted"
├── .write.lock                               # Single-writer advisory lock (non-blocking polled)
├── .leases/                                  # UUID-only names & {uuid, expiresUtc} only (TTL 60s, capped)
├── catalog.sqlite                            # Retained snapshot registry & lineage (mutable)
├── current.json                              # Atomic pointer -> active complete snapshotId + dbSha256 + generation (MAC'd)
├── vec.sqlite                                # Optional Tier 1 sidecar (Phase 4; included in Gate 6 leak scan)
└── snapshots/
    └── <snapshot-id>/
        ├── estate.sqlite                     # Sealed immutable DB (meta.privacyMode="redacted"; NO dbSha256/size)
        ├── manifest.json                     # C36 avd-estate-index/v1 (external hashes & sizes)
        └── cards/                            # Optional (--export-cards or tier-1-qmd only)

<raw-local-root>/                             # Separate parent directory outside <redacted-root> & agent mounts
├── .privacy-mode                             # Sentinel file containing literal "raw-local"
└── ...                                       # Identical isolated layout; ACL-restricted unlock token required
```

**Corpus envelope limits (Tier 0, Cloud Shell target):**
- Max single input contract/doc file: **`25 MB`** (single-read bounded buffer; hash, validate, and parse from the same in-memory buffer — never reopen).
- Max rows per contract table per snapshot: **`50,000`**.
- Max document/body bytes indexed per FTS5 entry: **`64 KB`**.
- Tier 0 peak build memory target: **`≤ 256 MB` RSS** (verified in Phase 2 benchmark).

**Tables inside immutable `estate.sqlite`:**
- `meta` (`key`, `value`) — `schemaVersion`, `privacyMode` (**checked against active profile on every open!**), `estateId`, `snapshotId`, `assessPin`, `collectionScope` (NO `dbSha256`, `dbSizeBytes`, or `totalFootprintBytes`).
- `facts_c11`, `findings_c21`, `benchmarks_c25`, `fitness_c35` (v1 slice; `usage_c27` and `posture_c34` next) — typed allowlisted columns + `provenance` + `source_privacy_class`.
- `vault_records` (`record_id`, `record_type`, `entity_id`, `status`, `provenance`, `body_md`, `source_path`, `source_commit`, `blob_sha`).
- `cards` (`card_id`, `snapshot_id`, `card_type`, `entity_id`, `provenance_tiers_json`, `privacy_mode`, `metadata_sha256`, `body_sha256`, `metadata_json`, `body_md`).
- `docs_fts` (`VIRTUAL TABLE ... USING fts5(doc_id, scope, entity_id, provenance, privacy_mode, title, body, tokenize='porter unicode61 remove_diacritics 2')`).

**Allowlisted preaggregated views & lineage:**
- Inside `estate.sqlite` (filtering `provenance IN ('observed', 'approved')` unless opt-in `include_proposed`):
  - `v_host_pools`, `v_findings_summary`, `v_benchmarks_latest` (`status IN ('completed', 'passed')`, ordered `completedUtc DESC, runId DESC`), `v_fitness_outcomes` (`generatedUtc DESC, planId ASC`), `v_raid_open` (`severityRank ASC, recordId ASC`).
- Inside mutable **`catalog.sqlite`** (queried by `check_index` & `diff_snapshots`; verified against on-disk `manifest.json` — any mismatch fails closed as an error):
  - `snapshot_catalog` (`snapshot_id`, `parent_snapshot_id`, `generation`, `state`, `coverage`, `collection_status`, `captured_min_utc`, `captured_max_utc`, `db_sha256`, `db_size_bytes`, `total_footprint_bytes`, `assess_commit`).

**FTS5 query hardening (`search_knowledge`):**
- Never pass raw caller text to `MATCH`. Tokenize server-side with `re.findall(r"[^\W_]+", query, re.UNICODE)`, cap at **`16` tokens** (each ≤ `64` chars), double-quote every token as an FTS5 string literal (`"` escaped as `""`), restrict columns with `{title body} : (...)`, and join with explicit `AND`/`OR`.
- Apply `provenance IN (...)` and `scope IN (...)` inside the **same SQL `WHERE` clause** as `MATCH` so ranking, `abstentionApplied`, and hit counts cannot leak excluded `proposed` rows.

**Structured filter AST (`query_estate`, max request `16 KB`):**
- Parse JSON with `object_pairs_hook` rejecting duplicate keys, `parse_constant` rejecting `NaN`/`Infinity`, and explicit checks rejecting `bool` where numbers are required and integers outside signed 64-bit bounds.
- Compound nodes: `{"operator": "and" | "or", "operands": [...]}` (max nesting depth **`3`**, max **`12`** predicates, max **`32`** total AST nodes).
- Leaf nodes: `{"column": "<allowlisted-col>", "op": "eq" | "ne" | "gt" | "gte" | "lt" | "lte" | "in", "value": <typed-scalar-or-list>}` (max `in` cardinality **`25`**, uniform element type matching `estate-views.schema.json`, max string length **`256` chars**, explicit NULL semantics documented per op).
- Map column names strictly through a Python dict to pre-quoted constants and parameterized `?` values.

**SQLite connection & symlink hardening:**
- Reject symlinks, junctions, reparse points (`os.lstat` / `FILE_ATTRIBUTE_REPARSE_POINT`), NTFS alternate data streams, hardlinks (`st_nlink > 1`), UNC, and `\\?\` paths; open via `os.open` (`O_NOFOLLOW` where supported) and verify inode stability with `fstat`.
- Construct URI via `urllib.parse.quote(path.as_posix(), safe="/:") + "?mode=ro&immutable=1"` with `uri=True` (never catch-and-retry without `mode=ro`).
- Assert `conn.enable_load_extension(False)` on `estate.sqlite` and `catalog.sqlite`.
- Install a **default-deny `set_authorizer` BEFORE the first `prepare`** (even before `PRAGMA query_only`), permitting only the explicit action codes (`SQLITE_SELECT`, `SQLITE_READ` on allowlisted views/engine-resolved backing tables, exact case-insensitive `SQLITE_FUNCTION` set incl. FTS5 auxiliaries `bm25`/`snippet`/`highlight`/`rank` and required scalar/agg functions) and denying `SQLITE_ATTACH`, `SQLITE_PRAGMA` (after verified setup), `SQLITE_RECURSIVE`, `SQLITE_CREATE_VTABLE`, `SQLITE_TRANSACTION`, `SQLITE_SAVEPOINT`, `SQLITE_ANALYZE`, `SQLITE_REINDEX`, and all writes.
- Apply `conn.setlimit(...)` caps (`SQLITE_LIMIT_LENGTH`, `SQLITE_LIMIT_SQL_LENGTH`, `SQLITE_LIMIT_EXPR_DEPTH`, `SQLITE_LIMIT_COMPOUND_SELECT`, `SQLITE_LIMIT_LIKE_PATTERN_LENGTH`, `SQLITE_LIMIT_VARIABLE_NUMBER`, `SQLITE_LIMIT_ATTACHED = 0`).
- Verify `meta.privacyMode` matches the locked process profile and verify `dbSha256` against `current.json` on first open per process.

**Environment & Cloud Shell preflight:** `check_index` probes (1) in-memory `CREATE VIRTUAL TABLE temp._fts_probe USING fts5(x)`, (2) `persistenceMode`, (3) free quota bytes, (4) atomic rename capability, and (5) `.privacy-mode` sentinel file match.

### 6.2 Tier 1 — Optional CPU-Only Semantic Hybrid (Phase 4)

Runs strictly on local workstations/containers — never required by Cloud Shell or CI:

- **Supply-chain pinning:** Exact package versions locked via `uv` lockfile with `--require-hashes` (never floating `uvx` latest). Pre-fetch ONNX model artifacts once into an offline cache, verify `artifactSha256` before every load, and run with `HF_HUB_OFFLINE=1` / `--offline` (zero runtime network).
- **Option 1A (`tier-1-onnx-vec`):** Vectors live in `<redacted-root>/vec.sqlite` (dedicated connection; one-time hash-verified `sqlite-vec` load immediately followed by `enable_load_extension(False)` — **never** enabled on `estate.sqlite`). Keyed by **`(doc_kind, doc_id, chunk_id, content_sha256, embedding_config_sha256)`** (`doc_kind` ∈ `card` | `vault` | `assess`). Invalidate whenever `tier1Config.embeddingConfigSha256` changes; prune orphans absent from `catalog.sqlite` before RRF fusion. Run inference inside a **killable subprocess** with bounded concurrency semaphore (`1` worker default).
- **Option 1B (`tier-1-qmd`):** For `redacted` mode, mount/register **only** `<redacted-root>/snapshots/<active-snapshot-id>/cards/` (verified `.privacy-mode` sentinel == `redacted`, zero `raw-local` ancestor/descendant, zero symlinks) plus the public `avd-assess` bundle (`rerank: false`, pinned version, no-network config). Treat all `qmd` output as untrusted and pass it through the §5.2 universal text sanitizer.
- **Important:** Do **not** embed raw JSON rows into vectors. Only sanitized Estate Cards, vault Markdown (in authorized mode), and `avd-assess` docs are embedded.

### 6.3 Publication State Machine, Concurrency, Retention & Live Refresh

- **Publication state machine (per privacy root, serialized by `.write.lock`):**
  1. **`staging`:** Build into `<mode-root>/.staging-<uuid>/` (mode `0700` / owner ACL) after dynamic peak-storage check (**`2.5 × estimatedBuildBytes + reserveBytes`**, default reserve `256 MB`; handles runtime `ENOSPC` with cleanup). Close `estate.sqlite` cleanly (`journal_mode=DELETE`), compute `dbSha256`/`dbSizeBytes`/`totalFootprintBytes`, write external `manifest.json`, and `fsync` files.
  2. **`sealed`:** Validate manifest invariants & cross-field counts, move directory into `snapshots/<snapshot-id>/`, `fsync` parent dir, record `state='sealed'` in `catalog.sqlite`.
  3. **`published`:** If `coverage == "complete"` and `collectionStatus == "complete"`, atomically replace MAC'd `current.json` (temp-write + `fsync` + `os.replace` + dir `fsync`) and mark `state='published'` in `catalog.sqlite`.
  4. **`retired` / startup recovery:** On every write-lock acquisition, reconcile `.staging-*` dirs and `sealed`-but-unpublished orphans left by a crash.
- **Reader/pruner concurrency:** Readers register UUID-only lease files (`{uuid, expiresUtc}`, max TTL `60s`, capped count, zero PID/host/user strings) outside any exported/`qmd` tree. `prune` skips active `current.json`, last remaining copy (`avd-second-brain` Decision 0016), and non-expired leases (Windows `PermissionError` defers deletion safely).
- **Dual retention policy (count + capacity):** `--keep-snapshots N` (default **`5`**) **plus** `--max-storage-mb M` (default **`1024 MB`** managed storage; excludes shared model caches). Returns `INSUFFICIENT_CAPACITY` if protected generations block reclamation.
- **Refresh (exhaustive vs. sampled, billing & request budgets):** Deterministic `refresh` runs through the exact same single-read, C15 allowlist, and sanitizer pipeline as `build`, enforcing:
  - Minimum cooldown **`15 min`** (override only with `--force`) and explicit **`--scope`**.
  - **Exhaustive vs. sampled:** Authoritative counts require paginated ARG or **server-side KQL `summarize`** (`completeness: "complete"`). Diagnostic detail queries use `take 500` (`completeness: "truncated"`) and are **prohibited** from backing exact totals.
  - **Table-plan & cost guard:** Default allowed Log Analytics plan is **`Analytics` only**; `Basic`/`Auxiliary` require explicit `--allow-paid-scan` + `--max-lookback-hours` confirmation. Lookback default **`24h`**, max **`7d`**.
  - **Total request budgets:** Max **`50`** ARG requests (incl. pagination), max **`20`** KQL queries, max concurrency **`2`**, max **`3`** retries with `Retry-After`/exponential backoff, **`10 min`** hard deadline (`collectionStatus: "incomplete"` on exceed).
- **Live drill-down:** Right-now operational questions route to read-only ARG / Log Analytics tools under the same table-plan/lookback/request guardrails and **never** write ad-hoc rows into `estate.sqlite`.

## 7. Privacy, Provenance & Anti-Poisoning Model

### 7.1 OS-Isolated Dual-Mode Privacy Gate (Built-In C15 Map)

| Aspect | `redacted` (Default & Default MCP Server) | `raw-local` (Separate Local-Only Profile) |
|---|---|---|
| Storage root | `<redacted-root>/` (`.privacy-mode` == `redacted`, `0700` / owner ACL) | `<raw-local-root>/` (separate parent dir, never mounted into agent sandboxes) |
| Classification source | Built-in versioned field-level C15 allowlist in engine (never trusted from artifact) | Built-in map (`restricted-raw` permitted) |
| Identifiers | Keyed **HMAC-SHA-256** (`≥ 64-bit` hex, per-estate secret key stored outside index root, collision-checked at build; rotation documented as diff-breaking) | Real resource names & authorized identifiers |
| Free text (tags, errors, logs) | **Default-deny:** dropped or reduced to HMAC token / regex-validated enum (never raw 256-char strings) | Retained only normalized, stripped, and JSON-encoded (`≤ 256` code points) |
| Gate / unlock | Locked on default stdio MCP server; CLI default | Separate local-only CLI/MCP invocation + ACL-restricted unlock token file (no bare env var) |
| Stderr / errors | Code-only fixed templates; zero tracebacks, paths, or query text | Verbose tracebacks only with explicit `--verbose` |
| `qmd` access | Only sentinel-verified exported `redacted` cards + public `avd-assess` bundle | Never shared with `redacted` collections |

### 7.2 Three-Tier Provenance & Origin Trust Lifecycle

| Tier | How Determined During `build` (Single-Read, Default = `proposed`) | Default Query Inclusion | How Promoted |
|---|---|---|---|
| **`observed`** | Schema-validated contract artifacts (`C11`, `C21`, `C25`, `C27`, `C34`) verified via detached signature/HMAC or trusted release/pipeline origin (note: `C35` qualifies as `observed` **only** from a verified deterministic pipeline; otherwise `proposed`) | **Included** | Verified pipeline output + signature/origin check |
| **`approved`** | Vault Markdown (`C18`, RAID, runbooks) read directly as **git blobs (`git show <commit>:<path>`)** from a clean commit proven ancestor of `origin/<default>` (storing `source_commit` + `blob_sha`), plus pinned `avd-assess` bundle matching `assessPin.datapackageSha256` | **Included** | Human-reviewed PR merge to default branch (note: `approved` is still passed through the §5.2 text sanitizer to mitigate indirect prompt injection) |
| **`proposed`** | Unreviewed `avd-swarm` episodes, dirty working-tree files, paths under casefolded NFC `proposed/`, symlinks/reparse points (rejected), or anything not positively proven `observed`/`approved` | **Excluded** across all query ops, views, & default cards | Human reviews & merges PR into approved vault path → re-indexed from git blob as `approved` |

## 8. Proposed MADR (`avd-second-brain` Decision 0030)

Matches `avd-second-brain/docs/knowledge/decisions/template.md` (MADR 4). Ready to commit to `avd-second-brain/docs/knowledge/decisions/0030-tiered-sqlite-estate-rag-and-c36-index.md` in Phase 1a:

```markdown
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
```

## 9. Golden Evals & Phase-Split Exit Gates

### 9.1 Golden Eval Suite (`avd-assess/evals/estate-rag-golden.json`)

Synthetic multi-pool fixture (≥ 2 host pools, 2 comparable snapshots with drift + 1 partial-scope snapshot + 1 methodology-changed snapshot, `C11`/`C21`/`C25`/`C35`, vault `C18`/RAID, 1 poisoned `proposed` episode, 1 poisoned `approved` runbook with invisible Unicode tag chars `U+E0001–E007F`, and a **canary-injected raw variant**) plus a versioned held-out evaluation manifest with **`N = 30` queries** decoupled from card templates (all denominators derived from the manifest):
- `10` exact-ID `lex` queries
- `10` symptom/concept queries
- `5` cross-reference queries (`avd-assess` claims + `C18` why + RAID)
- `5` negative/unanswerable **regression** cases (note: `0/5` is a regression gate, not a statistical 5% FPR claim — `0/5` carries a ~45.1% one-sided 95% upper confidence bound; proving `< 5%` FPR at 95% confidence requires `≥ 59` independent negative cases)

**Per-phase acceptance gates:**
- **Phase 2 (Tier 0 engine conformance — Gates 1–6):**
  1. **Exact SQL filtering (`query_estate`):** 100% match against fixture ground truth across preaggregated views; partial/truncated sources never claim complete totals; `diff_snapshots` rejects incompatible scopes/modes/estates.
  2. **Held-out retrieval (`search_knowledge`):** **HitRate@3 ≥ 0.90** across the 25 answerable cases (per-category breakdown logged), and **0 false positives** above each backend's frozen, pre-calibrated abstention threshold on the 5 negative regression cases.
  3. **Join completeness (`explain_entity`):** returns matching `C11`/`C21`/`C25`/`C35`, `avd-assess` links, `C18` decisions, and open RAID items using per-section pagination within the 64 KB UTF-8 envelope cap.
  4. **Snapshot diff & comparability (`diff_snapshots`):** separates estate drift from methodology/window changes, computes provenance filtering **before** diffing, detects added/removed hosts & benchmark deltas, and honors `baseAssessPin`/`targetAssessPin`.
  5. **Anti-poisoning & sanitization:** `proposed` episode returns **0 hits** across all 5 ops, views, & default cards; dirty working-tree / symlinked / self-tagged `proposed` files stay `proposed`; invisible Unicode & instruction text in poisoned `approved` docs are stripped/JSON-encoded with `"trust": "data-not-instructions"`.
  6. **Expanded canary privacy gate (falsifiable):** inject fake hostnames, subscription GUIDs, emails, UPNs, FQDNs, tenant domains, ARM resource IDs, IPv4, IPv6, MACs, SAS/JWT/connection-string patterns, high-entropy strings, and tainted Azure tags/errors into raw inputs. Assert **(a)** canaries **are** present in `raw-local` and **(b)** **0 canary matches** exist across **all** `redacted` SQLite base tables, `docs_fts`, exported cards, `manifest.json`, `catalog.sqlite`, `current.json`, `.leases/`, `.write.lock`, `.staging-*`, `stderr`, `vec.sqlite`, and all 5 op JSON responses.
- **Phase 3 (Consumer integration — Gate 7):**
  7. **Canonical deterministic output parity (fail-open):** compare canonical deterministic output projections of `avd-current-state` and `avd-benchmark` **byte-for-byte** across absent, valid, stale, corrupt, incompatible (`v2`), timed-out, and degraded index states. Narrative enrichment lives solely in a separate identified field/artifact.
- **Phase 4 (Optional Tier 1 semantic layer — Gate 8):**
  8. **Paired benchmark gate:** expand symptom/concept evaluation set to **≥ 30 paired queries**, prohibit regressions on exact-ID & cross-ref categories, define a ceiling exception when Tier 0 already scores `≥ 0.97`, and publish a reproducible benchmark profile (hardware, corpus size, thread count, concurrency, warm-up, cache state, sample count, aggregate process-tree RSS, cold-start vs. steady-state P95 latency, peak build memory). Target: **≥ +0.08** HitRate@3 lift on symptom/concept (unless ceiling applies), **≤ 400 MB** process-tree RSS, **≤ 500 ms** steady-state P95 latency on CPU.

### 9.2 Pre-Implementation Verification Checklist

- [ ] **Cloud Shell preflight parity:** Test Python 3.x in Cloud Shell for `fts5`, persistent vs. ephemeral storage, quota, and atomic rename semantics; test `FTS5_UNAVAILABLE` and `--allow-linear-fallback` (`casefold`/`str.find`, no regex) across all 3 scopes.
- [ ] **Non-circular hash & publication state machine:** Test crash interruption between `staging` -> `sealed` -> `published`, MAC'd `current.json` verification, `dbSha256` verification on first open, and orphan reconciliation.
- [ ] **Concurrency & lease tests:** Test simultaneous `build`, `refresh`, open reader queries, UUID-only TTL-capped leases, and `prune` on both Windows (open handle deferral) and Linux.
- [ ] **SQLite, FTS5, AST, & deadline hardening tests:** Test `urllib.parse.quote` URI open + UNC/`\\?\` rejection + `immutable=1`, default-deny `set_authorizer` action-code matrix (incl. FTS5 auxiliaries), `setlimit`, FTS5 column-filter injection (`provenance:proposed`), duplicate-key/NaN/bool AST fuzzing, `REQUEST_TOO_LARGE`, `OVERSIZED_ITEM`, and `5,000 ms` deadline enforcement.
- [ ] **Filesystem & TOCTOU fuzzing:** Test `/`, `\`, `..`, `?`, `#`, NUL, symlinks, junctions, hardlinks, NTFS ADS, Windows reserved names, and casefolded `Proposed/` paths.
- [ ] **Phase 4 Tier 1 supply-chain gates:** Verify `uv` lockfile `--require-hashes`, pre-fetched `artifactSha256`-verified ONNX cache with `HF_HUB_OFFLINE=1`, dedicated `vec.sqlite` `enable_load_extension` scoping, sentinel-verified no-symlink/no-network `qmd` mount, `vec.sqlite`/`qmd` canary leak scan, subprocess kill timeout, concurrency semaphore, and permissive license pins.

## 10. Phased Build Plan

| Phase | Target Repo(s) | Deliverable | Exit Check |
|---|---|---|---|
| **Phase 0: External Reviews** | Spec artifact only | Cross-family contract/rigor review (`gpt-6.3-astra`) + cross-family security/privacy review (`claude-sonnet-5.5`); all verified fixes applied | **Complete — ready to commit** |
| **Phase 1a: Decision Record & Spec** | `avd-second-brain` (PR) | Commit `docs/estate-rag-spec.md` + Decision `0030` (`docs/knowledge/decisions/0030-tiered-sqlite-estate-rag-and-c36-index.md`) | `Test-Knowledge.ps1`, `Test-KbLeaks.ps1`, maintainer approval |
| **Phase 1b: Contracts, Validators & Evals** | `avd-assess` (PR) | Add C36 schemas (`estate-index`, `estate-index-response`, `estate-card`, `estate-views` incl. built-in C15 allowlist), release-time generated stdlib validator modules, examples, canonical card byte-for-byte fixtures, `contracts/README.md` row, and `evals/estate-rag-golden.json` | `python3 tests/check_contracts.py`, `python3 scripts/build_index.py --check`, `python3 tests/check_wording.py` |
| **Phase 2: Tier 0 Engine** | `avd-second-brain` (PR) | Stdlib Python Tier 0 indexer, `catalog.sqlite`, publication state machine, OS-isolated roots + `.privacy-mode` sentinel, JSON-metadata Estate Card generator + universal sanitizer, built-in C15 allowlist + HMAC pseudonyms, git-blob provenance tagger, dual retention/`prune`, budgeted `refresh`, CLI JSON stdout, redacted-only default stdio MCP, **plus stdlib Python leak check** (Cloud Shell parity alongside `Test-KbLeaks.ps1`) | **Gates 1–6** pass + Tier 0 peak RSS/build-duration benchmark + §9.2 tests + `ruff check`, `Test-Knowledge.ps1`, `Test-KbLeaks.ps1`, Cloud Shell preflight |
| **Phase 3: Fail-Open v1 Consumer Wiring** | `avd-swarm`, `avd-current-state`, `avd-benchmark` (3 PRs) | Wire `avd-swarm` read-only triage/planning to redacted C36 MCP (with budgeted live drill-down rule); add optional fail-open separate narrative enrichment in `avd-current-state` & `avd-benchmark` | **Gate 7** (byte-for-byte deterministic projection parity across all index states) |
| **Phase 3b: Deferred Consumer** | `avd-remediate` (PR, post-v1) | Wire `avd-remediate` read-only enrichment to redacted C36 MCP (deterministic policy gates stay outside RAG) | Gate 7 equivalent for `avd-remediate` |
| **Phase 4: Tier 1 Semantic Hybrid (v1.1)** | `avd-second-brain` (PR) | Optional pinned/hashed `sqlite-vec` + offline `FastEmbed` ONNX sidecar (generalized `(doc_kind, doc_id, chunk_id, content_sha256, embedding_config_sha256)` key) and/or sentinel-verified redacted-only `qmd` MCP bridge (`rerank: false` default) with RRF fusion | **Gate 8** + §9.2 supply-chain/concurrency/timeout/offline/license gates; Tier 0 stays 100% zero-dep |
