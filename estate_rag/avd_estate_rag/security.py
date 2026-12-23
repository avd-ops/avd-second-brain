"""Security, sanitization, path/TOCTOU hardening, OS-isolated privacy roots,
built-in C15 allowlist enforcement, HMAC pseudonymization, and MAC'd current.json.

Personal project, not for production, as is; not affiliated with the author's employer,
Liquidware, ServiceNow or Microsoft.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import stat
import sys
import unicodedata
from pathlib import Path
from typing import Any

from ._c36_validators import C15_FIELD_ALLOWLIST, ERROR_TEMPLATES

MAX_INPUT_FILE_BYTES = 25 * 1024 * 1024
MAX_RAW_LOCAL_FREE_TEXT = 256
MAX_SNIPPET_CODE_POINTS = 300
MAX_SNIPPET_BYTES = 300

_RESERVED_WIN_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}
_STRIP_CATEGORIES = frozenset({"Cc", "Cf", "Co", "Cs"})
_ESTATE_ID_RE = re.compile(r"^est-[a-f0-9]{16}$")
_SNAPSHOT_ID_RE = re.compile(r"^[0-9]{8}T[0-9]{6}Z-[a-f0-9]{12}$")
_ENTITY_ID_RE = re.compile(r"^[a-z][a-z0-9-]{2,63}$")
_PSEUDONYM_RE = re.compile(r"^[a-z]{2,4}-[a-f0-9]{16}$")
_MODE_VALUES = frozenset({"redacted", "raw-local"})
_FILE_ATTRIBUTE_REPARSE_POINT = 0x0400


class C36Error(Exception):
    """Structured C36 error carrying an allowlisted errorCode (never raw paths or queries)."""

    def __init__(self, error_code: str, detail: str = "") -> None:
        if error_code not in ERROR_TEMPLATES:
            error_code = "NOT_FOUND"
        super().__init__(ERROR_TEMPLATES[error_code])
        self.error_code = error_code
        self.detail = detail


def sanitize_text(
    text: Any,
    max_code_points: int = MAX_SNIPPET_CODE_POINTS,
    max_utf8_bytes: int | None = MAX_SNIPPET_BYTES,
) -> str:
    """Universal text sanitizer (spec 5.2): NFKC, strip Cc/Cf/Co/Cs (incl. tag chars), truncate."""
    if text is None:
        return ""
    if not isinstance(text, str):
        text = str(text)
    normalized = unicodedata.normalize("NFKC", text)
    cleaned_chars = []
    for ch in normalized:
        cp = ord(ch)
        if 0xE0000 <= cp <= 0xE007F:
            continue
        if unicodedata.category(ch) in _STRIP_CATEGORIES:
            continue
        cleaned_chars.append(ch)
    cleaned = "".join(cleaned_chars)
    if max_code_points is not None and len(cleaned) > max_code_points:
        cleaned = cleaned[:max_code_points]
    if max_utf8_bytes is not None:
        encoded = cleaned.encode("utf-8")
        if len(encoded) > max_utf8_bytes:
            cleaned = encoded[:max_utf8_bytes].decode("utf-8", errors="ignore")
    return cleaned


def _check_safe_segment(value: str, label: str) -> None:
    if not isinstance(value, str) or not value:
        raise C36Error("NOT_FOUND", f"empty {label}")
    if any(ch in value for ch in ("/", "\\", "?", "#", ":", "\x00")):
        raise C36Error("NOT_FOUND", f"illegal char in {label}")
    if ".." in value or value.endswith(".") or value.endswith(" "):
        raise C36Error("NOT_FOUND", f"unsafe segment in {label}")
    stem = value.split(".")[0].upper()
    if stem in _RESERVED_WIN_NAMES:
        raise C36Error("NOT_FOUND", f"reserved name in {label}")


def validate_estate_id(estate_id: str) -> str:
    _check_safe_segment(estate_id, "estate_id")
    if not _ESTATE_ID_RE.match(estate_id):
        raise C36Error("NOT_FOUND", "invalid estate_id")
    return estate_id


def validate_snapshot_id(snapshot_id: str) -> str:
    _check_safe_segment(snapshot_id, "snapshot_id")
    if not _SNAPSHOT_ID_RE.match(snapshot_id):
        raise C36Error("NOT_FOUND", "invalid snapshot_id")
    return snapshot_id


def validate_entity_id(entity_id: str) -> str:
    _check_safe_segment(entity_id, "entity_id")
    if not _ENTITY_ID_RE.match(entity_id):
        raise C36Error("NOT_FOUND", "invalid entity_id")
    return entity_id


def validate_card_filename(entity_key: str) -> str:
    _check_safe_segment(entity_key, "entity_key")
    if not _ENTITY_ID_RE.match(entity_key):
        raise C36Error("NOT_FOUND", "invalid card filename")
    return f"{entity_key}.md"


def reject_unsafe_root_string(raw_path: str | Path) -> Path:
    """Reject UNC paths, Windows extended-length device paths (\\\\?\\), and NUL bytes."""
    text = str(raw_path)
    if "\x00" in text:
        raise C36Error("NOT_FOUND", "NUL in root path")
    if text.startswith("\\\\") or text.startswith("//"):
        raise C36Error("NOT_FOUND", "UNC or device path rejected")
    if text.startswith("\\\\?\\") or text.startswith("//?/"):
        raise C36Error("NOT_FOUND", "extended-length path rejected")
    return Path(text)


def is_reparse_or_symlink(path: Path) -> bool:
    """Return True if path is a symlink, Windows junction, or reparse point."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    file_attrs = getattr(st, "st_file_attributes", 0)
    return bool(file_attrs & _FILE_ATTRIBUTE_REPARSE_POINT)


def assert_safe_file_path(path: Path) -> None:
    """Reject symlinks, reparse points, NTFS alternate data streams, UNC, and hardlinks."""
    raw = str(path)
    if "\x00" in raw:
        raise C36Error("NOT_FOUND", "NUL in path")
    if raw.startswith("\\\\") or raw.startswith("//"):
        raise C36Error("NOT_FOUND", "UNC path rejected")
    # Reject NTFS ADS (allow single Windows drive colon at index 1 only).
    colon_idx = raw.find(":")
    while colon_idx != -1:
        if not (os.name == "nt" and colon_idx == 1 and raw[0].isalpha()):
            raise C36Error("NOT_FOUND", "ADS colon rejected")
        colon_idx = raw.find(":", colon_idx + 1)
    if is_reparse_or_symlink(path):
        raise C36Error("NOT_FOUND", "symlink or reparse point rejected")
    try:
        st = os.lstat(path)
    except OSError as exc:
        raise C36Error("NOT_FOUND", "file unavailable") from exc
    if not stat.S_ISREG(st.st_mode):
        raise C36Error("NOT_FOUND", "not a regular file")
    if st.st_nlink > 1:
        raise C36Error("NOT_FOUND", "hardlink rejected")


def assert_no_symlink_ancestors(path: Path, stop_at: Path | None = None) -> None:
    cur = path
    stop_res = stop_at.resolve() if stop_at is not None else None
    while True:
        if is_reparse_or_symlink(cur):
            raise C36Error("NOT_FOUND", "symlink ancestor rejected")
        if stop_res is not None and cur.resolve() == stop_res:
            break
        if cur.parent == cur:
            break
        cur = cur.parent


def read_file_bounded(path: Path, max_bytes: int = MAX_INPUT_FILE_BYTES) -> tuple[bytes, str]:
    """Single-read bounded file reader with O_NOFOLLOW and fstat inode/nlink verification."""
    assert_safe_file_path(path)
    flags = os.O_RDONLY
    if hasattr(os, "O_BINARY"):
        flags |= os.O_BINARY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(str(path), flags)
    except OSError as exc:
        raise C36Error("NOT_FOUND", "open failed") from exc
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink > 1:
            raise C36Error("NOT_FOUND", "fstat regular/nlink check failed")
        if st.st_size > max_bytes:
            raise C36Error("REQUEST_TOO_LARGE", "input file exceeds 25 MB limit")
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise C36Error("REQUEST_TOO_LARGE", "input file grew past 25 MB limit")
            chunks.append(chunk)
        data = b"".join(chunks)
    finally:
        os.close(fd)
    return data, hashlib.sha256(data).hexdigest()


def ensure_owner_only_dir(path: Path) -> None:
    path = reject_unsafe_root_string(path)
    path.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        os.chmod(path, 0o700)


def check_sentinel(mode_root: Path, expected_mode: str) -> None:
    if expected_mode not in _MODE_VALUES:
        raise C36Error("NOT_FOUND", "invalid privacy mode")
    sentinel = mode_root / ".privacy-mode"
    if not sentinel.exists():
        raise C36Error("NOT_FOUND", "missing .privacy-mode sentinel")
    raw, _ = read_file_bounded(sentinel, max_bytes=64)
    val = raw.decode("utf-8", errors="strict").strip()
    if val != expected_mode:
        raise C36Error("NOT_FOUND", "privacy sentinel mismatch")


def assert_isolated_roots(redacted_root: Path, raw_local_root: Path) -> None:
    r = redacted_root.resolve()
    w = raw_local_root.resolve()
    if r == w or r in w.parents or w in r.parents:
        raise C36Error("INCOMPATIBLE_DIFF_SCOPE", "redacted and raw-local roots must not overlap")


def verify_raw_local_unlock(unlock_token_file: Path | None, expected_token: str | None = None) -> bytes:
    """Verify ACL-restricted unlock token file for raw-local mode (never a bare env var)."""
    if unlock_token_file is None:
        raise C36Error("NOT_FOUND", "raw-local requires an ACL-restricted unlock token file")
    token_path = reject_unsafe_root_string(unlock_token_file)
    assert_safe_file_path(token_path)
    if os.name != "nt":
        mode = stat.S_IMODE(os.lstat(token_path).st_mode)
        if mode & 0o077:
            raise C36Error("NOT_FOUND", "raw-local unlock token file permissions too broad")
    raw, _ = read_file_bounded(token_path, max_bytes=4096)
    token = raw.strip()
    if len(token) < 16:
        raise C36Error("NOT_FOUND", "raw-local unlock token too short")
    if expected_token is not None and not hmac.compare_digest(token, expected_token.encode("utf-8")):
        raise C36Error("NOT_FOUND", "raw-local unlock token mismatch")
    return token


def derive_source_privacy_class(contract: str) -> str:
    """Derive sourcePrivacyClass strictly from the built-in C15 map (never feeder metadata)."""
    spec = C15_FIELD_ALLOWLIST.get(contract)
    if spec is None:
        return "restricted-raw"
    classes = {f["privacyClass"] for f in spec["fields"]}
    if "pseudonymized-c11" in classes:
        return "pseudonymized-c11"
    if classes == {"public"}:
        return "public"
    return "pseudonymized-c11" if "public" in classes else "restricted-raw"


def get_c15_field_rule(contract: str, field_path: str) -> dict[str, Any] | None:
    """Look up a field rule in the built-in default-deny C15 map."""
    spec = C15_FIELD_ALLOWLIST.get(contract)
    if spec is None:
        return None
    for f in spec["fields"]:
        if f["path"] == field_path:
            return f
    return None


class Pseudonymizer:
    """Keyed HMAC-SHA-256 pseudonymizer with build-time collision detection."""

    def __init__(self, secret_key: bytes) -> None:
        if not isinstance(secret_key, (bytes, bytearray)) or len(secret_key) < 16:
            raise C36Error("NOT_FOUND", "HMAC secret key must be >= 16 bytes")
        self._key = bytes(secret_key)
        self._seen_reverse: dict[str, str] = {}

    def pseudonymize(self, prefix: str, raw_value: str) -> str:
        if _PSEUDONYM_RE.match(raw_value) and raw_value.startswith(f"{prefix}-"):
            return raw_value
        digest = hmac.new(self._key, f"{prefix}:{raw_value}".encode(), hashlib.sha256).hexdigest()[:16]
        token = f"{prefix}-{digest}"
        prev = self._seen_reverse.get(token)
        if prev is not None and prev != raw_value:
            raise C36Error("INCOMPATIBLE_DIFF_SCOPE", "HMAC pseudonym collision detected")
        self._seen_reverse[token] = raw_value
        return token


def compute_current_mac(payload: dict[str, Any], mac_key: bytes) -> str:
    unsigned = {k: v for k, v in payload.items() if k != "mac"}
    canonical = json.dumps(unsigned, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")
    return hmac.new(mac_key, canonical, hashlib.sha256).hexdigest()


def verify_current_mac(payload: dict[str, Any], mac_key: bytes) -> bool:
    mac = payload.get("mac")
    if not isinstance(mac, str) or len(mac) != 64:
        return False
    expected = compute_current_mac(payload, mac_key)
    return hmac.compare_digest(mac, expected)


def emit_stderr_error(error_code: str, privacy_mode: str = "redacted", verbose: bool = False, detail: str = "") -> None:
    """Emit code-only fixed-template stderr in redacted mode; verbose detail only in raw-local."""
    code = error_code if error_code in ERROR_TEMPLATES else "NOT_FOUND"
    record: dict[str, str] = {"errorCode": code, "message": ERROR_TEMPLATES[code]}
    if privacy_mode == "raw-local" and verbose and detail:
        record["detail"] = sanitize_text(detail, max_code_points=256, max_utf8_bytes=256)
    sys.stderr.write(json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n")
    sys.stderr.flush()
