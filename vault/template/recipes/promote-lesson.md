---
id: promote-lesson
intent: Redact and generalize a real-run lesson before proposing an upstream PR
position_files:
  - README.md
gateway_checks:
  - scripts/check_vault_health.py
exit_criteria:
  - Zero GUIDs, SAS tokens, IPs, emails, tenant names, or private repo names remain
  - Promoted entry cites only public pinned evidence URLs
---

# Recipe: Promote a lesson upstream

1. Confirm the finding is generalizable beyond your private environment.
2. Strip all tenant identifiers, GUIDs, domains, IPs, emails, and private repo names.
3. Add a `promote:` front-matter block targeting `avd-assess` or `avd-second-brain` and validate locally before opening a PR.
