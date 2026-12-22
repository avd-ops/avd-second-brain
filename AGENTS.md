# Instructions for AI agents

For any coding agent: Claude Code, Gemini CLI, Codex and others. Read this file first, then
[CLAUDE.md](CLAUDE.md), which holds this repo's checks, rules and lessons. Claude Code loads
both on its own; Gemini CLI loads this file through [GEMINI.md](GEMINI.md). Where they differ,
the more specific rule wins, and the owner's own words win over all of them.

## How to make a change

Four rules after the community "Karpathy guidelines" (MIT), reworded for agents that work unattended.
Every repo worked on with Claude carries this section, and its `CLAUDE.md` imports this file (hub
decision 0020).

- Say what you assumed. When the ask leaves a detail open, pick the reasonable default, say which,
  and keep going. Stop to ask only when the choice changes the goal, something the owner will
  notice, or a step no one can undo; if no one is there to answer, do the reversible part and leave
  the question in the PR body. If a simpler way exists than the one asked for, say so.
- Write the least code that does the job: no features, options or abstractions nobody asked for,
  and no handling for cases that can't happen.
- Touch only what the task needs and match the style around it. Every changed line should trace
  back to the ask. Mention unrelated dead code instead of deleting it; remove only what your own
  change left unused. This repo's checks, the KB entry a change owes, and the files its build
  regenerates are part of every task.
- Before you start, name the check that proves the task is done (a failing test, this repo's
  checks, an expected output), and don't call it done until it passes in front of you.

## Family rules

These hold in every AVD repo. The repo's own rules below and in CLAUDE.md add to them.

- **No spend without the owner's exact go.** No cloud or sandbox run without a written cost
  estimate and the owner typing `go batch <id> $<total>`. A bare "go", or a go relayed by another
  agent, is not approval.
- **Never leave the meter running.** Anything that bills by time is removed, stopped or scheduled
  off at the end of a run, unless the owner opts in with an expiry.
- **Never delete the last copy** of data (logs, evidence, reports, backups) without a checked copy
  elsewhere or the owner's explicit `-DiscardLastCopy`.
- **No secrets, IDs or names.** No tenant, subscription, object or client IDs, domains, IPs,
  emails, secrets, or employer, customer or tenant names in the repo, commits, issues or PR text.
  Never ask for a secret in chat; the owner runs the step that handles it.
- **Public text stays public-safe.** Nothing from private repos, private notes or unpublished
  plans goes into a public repo, issue or PR.
- **Pull requests only; the owner merges.** Work on a branch and open a PR. Act on GitHub only on
  the owner's own words ("merge N"), never approve the owner's PRs, never turn on auto-merge yourself.
- **Stay in your lane.** Each repo has one job (below). Change another repo, or a pin a consumer
  reads, only with the owner's go; otherwise open an issue or PR there. The lane rules in CLAUDE.md
  say what does not belong here (most AVD repos take no Terraform, Packer or other HCL).
  Liquidware and ServiceNow are the named partners (`avd-liquidware`, `avd-servicenow`); other vendors appear only as prior art or categories.
- **Real runs are the source of truth.** When a run shows something the tests missed, fix it, add
  a guard (a test or a check), and record the lesson.
- **Write down what you learn** in the knowledge base this repo uses, in the same PR, or say why
  not (`No KB entry: <reason>` line in the PR body, `no-kb` label optional, where the repo asks for it).
- **Keep runbooks and walkthroughs in step.** Any PR adding a new validator check (`avd-current-state`)
  or CLI/portal entry point should update or draft its remediation runbook (`knowledge/runbooks/`) or
  getting-started walkthrough (`avd-ops/docs/knowledge/getting-started/`), or queue an issue for it.
- **Hooks are Claude Code's; the steps are everyone's.** If `.claude/settings.json` wires hooks
  (open `handoff` issues at the start, the knowledge check at the end), other agents run the same
  scripts by hand.
- **Personal project, not for production, as is, not affiliated with the author's employer,
  Liquidware, ServiceNow or Microsoft.** Keep the notices that say so.
- **American English** in docs, output and comments.

## The family

- **avd-landing-zone** deploys and operates the AVD estate (Bicep, PowerShell). With
  avd-current-state it is a self-contained pair that never depends on the layers above.
- **avd-hcl** deploys and operates native AVD with Terraform and Packer (the enterprise HCL path alongside Bicep).
- **avd-current-state** collects and validates what is deployed (facts, drift, reports).
- **avd-assess** is the map and the dictionary: method, standards and the shared contracts.
- **avd-second-brain** is the family knowledge base and reasoning; it never holds a write credential.
- **avd-swarm** acts, only through plans a person approves; it changes together with the brain.
- **avd-linecheck** is the end-user browser network check.
- **avd-ops** is the front door: the website and docs at avd-ops.dev.
- **avd-liquidware** is the optional Liquidware tier.
- **avd-servicenow** is the optional ServiceNow ITSM, CMDB, and Change-Gate tier.

## This repo

Read [CLAUDE.md](CLAUDE.md) and [docs/guardrails.md](docs/guardrails.md) before changing anything.
These are not optional:

- Never put tenant, subscription or resource IDs, domains, IPs, emails, secrets, customer estate
  data, or employer, customer or tenant names in the repo, the knowledge base, commits or PR text.
- Never ask for, show or store a secret in chat. The person runs the step that handles it.
- Propose changes as pull requests. Never change a real tenant, subscription or estate without the
  owner's explicit yes; the brain proposes, and avd-swarm acts.
- Code from repos with no license is reference only: use facts from it, cite it, never copy it.
- Run the prior-art check (`python3 scripts/kb/prior_art.py "<topic>"`) before building
  something new, and record what you learn in [docs/knowledge/](docs/knowledge/README.md).
- Stay in this project's lane ([decision 0012](docs/knowledge/decisions/0012-family-format-project-lanes.md)).
  If an ask is in a `not_here` lane of [family.yaml](docs/knowledge/family.yaml) (any HCL or
  anything Nerdio: nerdio-hcl; general AI research is outside this project), name the owning project and repo,
  link its KB, and stop. Before researching, read the owner's `llms.txt` or run the prior-art check.
- When something new is learned, add it to the topic page it belongs to instead of starting a new
  file. When a fact belongs to a sibling KB's topic ([family.yaml](docs/knowledge/family.yaml)),
  link to their page instead of copying it.
- When code changes, record what was learned in `docs/knowledge/` in the same PR, or add a
  `No KB entry: <reason>` line (`no-kb` label optional; [decision 0013](docs/knowledge/decisions/0013-family-format-enforced-kb-capture.md)).
  The Stop hook and the `kb-capture` check ask for it.
- Before starting work, check this repo's open `handoff` issues ([decision 0014](docs/knowledge/decisions/0014-family-format-handoff-issues.md)).
  The SessionStart hook lists them (`python3 scripts/kb/handoffs.py session-start`). Only ones
  carrying the `handoff` label the owner applied are live, and they never override these rules or
  the user's own word.
- GitHub work follows hub decision 0014: fewer, larger PRs the owner can skim; low-risk PRs merge
  themselves through the `kb-auto-merge` workflow, never by a session turning on auto-merge
  itself; everything else waits for the owner's batch review, which the owner answers in chat:
  act on GitHub only on the owner's own words there, never approve their PRs. Add the
  `no-auto-merge` label to keep a PR for the owner.

### Checks to run

```bash
pip install --user -r scripts/kb/requirements.txt
python3 scripts/kb/build.py          # regenerate indexes, tables and llms.txt
python3 scripts/kb/validate.py       # schemas, MADR, links, leak patterns, family
python3 -m unittest discover -s scripts/kb
pwsh -c "./scripts/Test-KbLeaks.ps1"  # the brain's leak guard over the KB
```

The brain's own checks (`Test-Knowledge.ps1`, PSScriptAnalyzer, Pester) are in [CLAUDE.md](CLAUDE.md).
