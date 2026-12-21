#!/usr/bin/env python3
"""Deterministic stdlib-only health check for an adopter private estate vault (avd-ops Decision 0049).

Checks:
  1. All relative Markdown links resolve on disk.
  2. Every environments/<env>/ directory has README.md, findings.md, timeline.md, snapshots/, and drift/.
  3. inbox/ contains zero automated health-*.md files (keeps inbox/ human-only).
  4. Paths listed in routing.yaml resolve on disk (when routing.yaml exists).
  5. Reports (non-fatal) orphan lessons and runbooks with zero inbound links.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

LINK_RE = re.compile(r"(?<!!)\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
FENCE_RE = re.compile(r"```.*?```", re.DOTALL)
INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
YAML_PATH_RE = re.compile(r"^\s*-\s+([A-Za-z0-9_./-]+\.(?:md|py|ps1|sh|yaml|yml|json))\s*$")


def _strip_code(text: str) -> str:
    return INLINE_CODE_RE.sub("", FENCE_RE.sub("", text))


def check_vault(root: Path) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []

    # 1. Human-only inbox hygiene
    inbox = root / "inbox"
    if inbox.is_dir():
        for p in sorted(inbox.glob("health-*.md")):
            errors.append(
                f"inbox hygiene: automated archive '{p.name}' must live in environments/<env>/health-history/, not inbox/"
            )

    # 2. Required structure for each environment
    env_root = root / "environments"
    if env_root.is_dir():
        for env_dir in sorted(d for d in env_root.iterdir() if d.is_dir()):
            for req_file in ("README.md", "findings.md", "timeline.md"):
                if not (env_dir / req_file).is_file():
                    errors.append(f"environment '{env_dir.name}': missing {req_file}")
            for req_dir in ("snapshots", "drift"):
                if not (env_dir / req_dir).is_dir():
                    errors.append(f"environment '{env_dir.name}': missing directory {req_dir}/")

    # 3. Relative Markdown links
    scan_files: list[Path] = []
    if (root / "README.md").is_file():
        scan_files.append(root / "README.md")
    for sub in ("decisions", "runbooks", "recipes", "lessons"):
        d = root / sub
        if d.is_dir():
            scan_files.extend(sorted(d.glob("*.md")))
    if env_root.is_dir():
        for env_dir in sorted(d for d in env_root.iterdir() if d.is_dir()):
            if (env_dir / "README.md").is_file():
                scan_files.append(env_dir / "README.md")

    inbound: dict[Path, int] = {}
    for md in scan_files:
        text = _strip_code(md.read_text(encoding="utf-8", errors="replace"))
        for m in LINK_RE.finditer(text):
            target = m.group(1)
            if re.match(r"^[a-z]+:", target) or target.startswith("#"):
                continue
            file_part = target.split("#", 1)[0]
            if not file_part:
                continue
            dest = (md.parent / file_part).resolve()
            if not dest.exists():
                rel_md = md.relative_to(root).as_posix()
                errors.append(f"broken link in {rel_md}: '{target}'")
            else:
                inbound[dest] = inbound.get(dest, 0) + 1

    # 4. routing.yaml targets
    routing = root / "routing.yaml"
    if routing.is_file():
        for n, line in enumerate(routing.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            m = YAML_PATH_RE.match(line)
            if m:
                rel_target = m.group(1)
                if not (root / rel_target).exists():
                    errors.append(f"routing.yaml:{n}: missing referenced path '{rel_target}'")

    # 5. Non-fatal orphan report for lessons and runbooks
    for sub in ("lessons", "runbooks"):
        d = root / sub
        if not d.is_dir():
            continue
        for md in sorted(d.glob("*.md")):
            if md.name == "README.md":
                continue
            if inbound.get(md.resolve(), 0) == 0:
                warnings.append(f"orphan {sub[:-1]}: {md.relative_to(root).as_posix()}")

    return errors, warnings


def main(argv: list[str] | None = None) -> int:
    default_root = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(description="Check adopter estate vault hygiene and links.")
    parser.add_argument("--root", type=Path, default=default_root, help="Vault root directory.")
    args = parser.parse_args(argv)

    errors, warnings = check_vault(args.root.resolve())
    for w in warnings:
        print(f"INFO {w}")
    for e in errors:
        print(f"ERROR {e}", file=sys.stderr)
    print(f"Vault health: {len(errors)} error(s), {len(warnings)} info item(s)")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
