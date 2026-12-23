#!/usr/bin/env python3
"""Stdlib-only sensitive-text and canary leak scanner for Cloud Shell parity with
scripts/Test-KbLeaks.ps1 and Gate 6 privacy verification.

  python3 scripts/check_kb_leaks.py
  python3 scripts/check_kb_leaks.py --paths docs/knowledge llms.txt --extended

Personal project, not for production, as is; not affiliated with the author's employer,
Liquidware, ServiceNow or Microsoft.
"""
from __future__ import annotations

import argparse
import hashlib
import re
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+\.)+[A-Za-z]{2,}")
ALLOWED_EMAIL_DOMAIN_RE = re.compile(r"@(example\.(com|org|net)|contoso\.com|users\.noreply\.github\.com)$", re.IGNORECASE)
IPV4_RE = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")
DOC_IPV4_RE = re.compile(r"^(0\.0\.0\.0|127\.|192\.0\.2\.|198\.51\.100\.|203\.0\.113\.)")
GUID_RE = re.compile(r"(?<![0-9a-fA-F])[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}(?![0-9a-fA-F])")
PLACEHOLDER_GUID_RE = re.compile(r"^[01-]+$")
UNC_RE = re.compile(r"(?<![A-Za-z0-9])\\{2,4}[A-Za-z0-9][A-Za-z0-9._-]*\\{1,2}[A-Za-z0-9$._-]+")
MACHINE_RE = re.compile(r"\b(?:DESKTOP|LAPTOP|WIN)-[A-Z0-9]{6,}\b")
WORD_RE = re.compile(r"[a-z0-9][a-z0-9&'.-]*")
HEX64_RE = re.compile(r"^[0-9a-fA-F]{64}$")

# Extended patterns for Gate 6 / estate index redacted scanning.
ARM_ID_RE = re.compile(r"/subscriptions/[A-Za-z0-9-]+/resourceGroups/", re.IGNORECASE)
IPV6_RE = re.compile(r"\b(?:[0-9a-fA-F]{1,4}:){7}[0-9a-fA-F]{1,4}\b|\b2001:db8:[0-9a-fA-F:]+", re.IGNORECASE)
MAC_RE = re.compile(r"\b(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}\b")
SAS_RE = re.compile(r"\bsv=[0-9]{4}-[0-9]{2}-[0-9]{2}&[^ \t\r\n\"']*sig=", re.IGNORECASE)
JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{4,}")
CONN_STR_RE = re.compile(r"AccountKey=[A-Za-z0-9+/=]{12,}", re.IGNORECASE)


@dataclass(frozen=True)
class LeakFinding:
    check: str
    path: str
    line: int
    message: str


def load_deny_hashes(deny_file: Path) -> set[str]:
    if not deny_file.is_file():
        return set()
    hashes: set[str] = set()
    for line in deny_file.read_text(encoding="utf-8", errors="replace").splitlines():
        item = line.strip().lower()
        if HEX64_RE.match(item):
            hashes.add(item)
    return hashes


def scan_text(
    text: str,
    path: str,
    deny_hashes: set[str] | None = None,
    extra_canaries: list[str] | None = None,
    extended: bool = False,
) -> list[LeakFinding]:
    """Scan text for sensitive identifiers, denylisted phrases, and optional literal canaries."""
    findings: list[LeakFinding] = []
    deny = deny_hashes or set()
    canaries = [c for c in (extra_canaries or []) if c]
    lower_canaries = [(c, c.lower()) for c in canaries]

    for line_no, line in enumerate(text.splitlines(), 1):
        hits: list[tuple[str, str | None]] = []

        for m in EMAIL_RE.finditer(line):
            if not ALLOWED_EMAIL_DOMAIN_RE.search(m.group(0)):
                hits.append(("email-or-upn", m.group(0)))

        for m in IPV4_RE.finditer(line):
            val = m.group(0)
            octets = [int(o) for o in val.split(".")]
            if any(o > 255 for o in octets):
                continue
            if not DOC_IPV4_RE.match(val):
                hits.append(("ip-address", val))

        for m in GUID_RE.finditer(line):
            val = m.group(0)
            if not PLACEHOLDER_GUID_RE.match(val):
                hits.append(("guid", val))

        for m in UNC_RE.finditer(line):
            hits.append(("unc-path", m.group(0)))

        for m in MACHINE_RE.finditer(line):
            hits.append(("machine-name", m.group(0)))

        if extended:
            for kind, pat in (
                ("arm-resource-id", ARM_ID_RE),
                ("ipv6-address", IPV6_RE),
                ("mac-address", MAC_RE),
                ("sas-token", SAS_RE),
                ("jwt-token", JWT_RE),
                ("connection-string", CONN_STR_RE),
            ):
                for m in pat.finditer(line):
                    hits.append((kind, m.group(0)))

        if deny:
            words = [m.group(0).rstrip(".") for m in WORD_RE.finditer(line.lower())]
            for idx in range(len(words)):
                for span in range(1, min(4, len(words) - idx + 1)):
                    phrase = " ".join(words[idx:idx + span])
                    digest = hashlib.sha256(phrase.encode("utf-8")).hexdigest()
                    if digest in deny:
                        hits.append(("denylisted-name", None))

        if lower_canaries:
            line_lower = line.lower()
            for raw_c, low_c in lower_canaries:
                if low_c in line_lower:
                    hits.append(("canary-match", raw_c))

        for kind, sample in hits:
            shown = (sample[:3] + "***") if sample else "a phrase on the denylist"
            findings.append(
                LeakFinding(
                    check=f"sensitive:{kind}",
                    path=f"{path}:{line_no}",
                    line=line_no,
                    message=f"Looks like sensitive data ({kind}: {shown}). Generalize it or remove it.",
                )
            )
    return findings


def collect_default_files(root: Path) -> list[Path]:
    files: list[Path] = []
    kb_dir = root / "docs" / "knowledge"
    if kb_dir.is_dir():
        for ext in ("*.md", "*.yaml", "*.toml"):
            files.extend(sorted(kb_dir.rglob(ext)))
    llms = root / "llms.txt"
    if llms.is_file():
        files.append(llms)
    return sorted(set(files))


def collect_paths(root: Path, raw_paths: list[str]) -> list[Path]:
    files: list[Path] = []
    for raw in raw_paths:
        p = Path(raw)
        if not p.is_absolute():
            p = root / p
        if p.is_dir():
            files.extend(sorted(x for x in p.rglob("*") if x.is_file()))
        elif p.is_file():
            files.append(p)
    return sorted(set(files))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--root", default=str(ROOT), help="repository root directory")
    ap.add_argument("--paths", nargs="*", help="optional explicit files or directories to scan")
    ap.add_argument("--extended", action="store_true", help="enable extended ARM/IPv6/MAC/SAS/JWT/connection-string checks")
    args = ap.parse_args(argv)

    root = Path(args.root).resolve()
    deny = load_deny_hashes(root / "knowledge" / "denylist.sha256")
    files = collect_paths(root, args.paths) if args.paths else collect_default_files(root)

    findings: list[LeakFinding] = []
    for fpath in files:
        try:
            rel = fpath.resolve().relative_to(root).as_posix()
        except ValueError:
            rel = fpath.as_posix()
        text = fpath.read_bytes().decode("utf-8", errors="replace")
        findings.extend(scan_text(text, rel, deny_hashes=deny, extended=args.extended))

    for f in sorted(findings, key=lambda x: (x.path, x.check)):
        print(f"ERROR   {f.check:<34} {f.path}  {f.message}")

    label = ", ".join(args.paths) if args.paths else "docs/knowledge/ and llms.txt"
    print(f"Scanned {len(files)} files under {label}")
    if findings:
        print(f"RESULT FAIL ({len(findings)} errors)")
        return 1
    print("RESULT PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
