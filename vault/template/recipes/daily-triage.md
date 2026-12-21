---
id: daily-triage
intent: Review daily health, drift, and open findings across all environments
position_files:
  - README.md
gateway_checks:
  - scripts/check_vault_health.py
exit_criteria:
  - Automated daily health archives live under environments/<env>/health-history/, never inbox/
  - Open FAIL/WARN findings are reviewed and linked to runbooks or decisions
---

# Recipe: Daily triage

1. Review each environment's `environments/<env>/daily-health.md` and latest `environments/<env>/drift/` delta.
2. Check open `FAIL` and `WARN` entries in `environments/<env>/findings.md`.
3. Triage any human quick-capture notes sitting in `inbox/`.
4. Run `python3 scripts/check_vault_health.py` to confirm zero broken links or hygiene issues.
