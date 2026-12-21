---
id: diagnose-incident
intent: Triage an incident using snapshots, drift deltas, decisions, and runbooks
position_files:
  - README.md
gateway_checks:
  - scripts/check_vault_health.py
exit_criteria:
  - Root cause cites concrete snapshots, drift files, or logs
  - Reusable fix is captured in runbooks/ or lessons/
---

# Recipe: Diagnose an incident

1. Inspect recent changes in `environments/<env>/timeline.md` and `environments/<env>/drift/`.
2. Check `decisions/` for intentional quirks before treating behavior as drift.
3. Search `runbooks/` and `lessons/` for matching symptoms or check IDs.
4. After resolving, record what actually happened in `lessons/YYYY-MM-DD-short-slug.md`.
