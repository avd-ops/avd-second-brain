---
id: pre-change-blast-radius
intent: Verify dependencies, cost estimate, and rollback path before executing a change
position_files:
  - README.md
gateway_checks:
  - scripts/check_vault_health.py
exit_criteria:
  - Affected pools, hosts, storage, and identities are listed with evidence
  - Owner approval and teardown/rollback steps are recorded
---

# Recipe: Pre-change blast radius

1. Identify all affected resources from the latest inventory snapshot or ephemeral live read.
2. Confirm no last copy of data will be deleted and no meter is left running after the run.
3. Record the decision and rollback plan in `decisions/ADR-NNNN-short-slug.md`.
