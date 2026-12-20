from dataclasses import dataclass, field
from pathlib import Path

SEVERITIES = ("low", "medium", "high")


@dataclass(frozen=True)
class Finding:
    file: str
    line: int
    severity: str
    source: str  # tool name, or "ai"
    problem: str
    evidence: str = ""
    fix: str = ""


@dataclass
class Review:
    files: dict[Path, str] = field(default_factory=dict)  # path -> kind
    findings: list[Finding] = field(default_factory=list)
    reused: int = 0  # AI answers taken from the cache
    missing: list[str] = field(default_factory=list)  # checks with no tool installed
    errors: list[str] = field(default_factory=list)  # checks that ran and broke
