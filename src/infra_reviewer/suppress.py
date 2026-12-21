"""Accepted findings, in .infra-reviewer/suppressions.yaml. Each one has a reason, an owner and an end date.

A critical finding, such as a committed secret or a database about to be destroyed,
can only be accepted by its exact fingerprint, never by a rule for many files.
"""
import datetime
import fnmatch
import re
from pathlib import Path

import yaml

from .config import own_path
from .models import Finding, Review

FILE = Path(".infra-reviewer/suppressions.yaml")
REQUIRED = ("reason", "owner", "expires")
KEYS = {"fingerprint", "rule", "source", "path", *REQUIRED}


def _fail(message: str):
    raise ValueError(f"{FILE}: {message}")


def _date(value, n: int) -> datetime.date:
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    try:
        return datetime.date.fromisoformat(str(value))
    except ValueError:
        _fail(f"entry {n}: expires must be a date such as 2027-03-31")


def load_suppressions(root: Path) -> list[dict]:
    path = own_path(root, FILE)
    if not path:
        return []
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or []
    if not isinstance(data, list):
        _fail("must be a list")
    entries = []
    for n, item in enumerate(data, 1):
        if not isinstance(item, dict):
            _fail(f"entry {n} must be a mapping")
        if set(item) - KEYS:
            _fail(f"entry {n}: unknown key {', '.join(sorted(set(item) - KEYS))}")
        if not item.get("fingerprint") and not item.get("rule"):
            _fail(f"entry {n}: needs a fingerprint or a rule")
        if "fingerprint" in item and not re.fullmatch(r"[0-9a-f]{16}", str(item["fingerprint"])):
            _fail(f"entry {n}: fingerprint must be 16 hex characters, in quotes")
        for key in REQUIRED:
            if not str(item.get(key) or "").strip():
                _fail(f"entry {n}: {key} is required")
        entries.append({k: str(v) for k, v in item.items() if k != "expires"}
                       | {"expires": _date(item["expires"], n)})
    return entries


def _matches(entry: dict, finding: Finding) -> bool:
    if entry.get("fingerprint"):
        return entry["fingerprint"] == finding.fingerprint
    if finding.severity == "critical":
        return False
    return (entry["rule"] == finding.rule
            and entry.get("source", finding.source) == finding.source
            and fnmatch.fnmatchcase(finding.file, entry.get("path", "*")))


def describe(entry: dict) -> str:
    what = f"fingerprint {entry['fingerprint']}" if entry.get("fingerprint") else f"rule {entry['rule']}"
    where = f" in {entry['path']}" if entry.get("path") else ""
    return f"{what}{where}, owner {entry['owner']}, until {entry['expires']}: {entry['reason']}"


def apply_suppressions(review: Review, entries: list[dict], today: datetime.date | None = None) -> None:
    """Move accepted findings out of review.findings. Expired entries accept nothing."""
    today = today or datetime.date.today()
    live = [e for e in entries if e["expires"] >= today]
    review.expired += [describe(e) for e in entries if e["expires"] < today]
    kept = []
    for finding in review.findings:
        entry = next((e for e in live if _matches(e, finding)), None)
        if entry:
            review.suppressed.append((finding, entry))
        else:
            kept.append(finding)
    review.findings = kept
