import hashlib
from dataclasses import dataclass, field
from pathlib import Path

SEVERITIES = ("low", "medium", "high", "critical")
AI_SEVERITIES = SEVERITIES[:3]  # only deterministic checks may call something critical


@dataclass(frozen=True)
class Finding:
    file: str
    line: int
    severity: str
    source: str  # tool name, or "ai"
    problem: str
    evidence: str = ""
    fix: str = ""
    rule: str = ""  # the tool's own id, such as CKV_AWS_18
    resource: str = ""  # Terraform address, for plan findings
    environment: str = ""
    anchor: str = ""  # hash of the flagged line, for findings that quote none; never shown

    @property
    def fingerprint(self) -> str:
        """Stable across line moves, different for a different problem or a different line.

        AI wording changes from run to run, so an AI finding is identified by its line alone.
        """
        what = self.evidence or self.resource or self.anchor
        parts = [self.source, self.rule, self.file, " ".join(what.split())]
        if self.source != "ai":
            parts.append(" ".join(self.problem.split()))
        return hashlib.sha256("\0".join(parts).encode()).hexdigest()[:16]


@dataclass
class Review:
    files: dict[Path, str] = field(default_factory=dict)  # path -> kind
    others: list[Path] = field(default_factory=list)  # files of no known kind, still scanned for secrets
    findings: list[Finding] = field(default_factory=list)
    suppressed: list[tuple[Finding, dict]] = field(default_factory=list)
    expired: list[str] = field(default_factory=list)  # suppressions past their date
    plans: list[str] = field(default_factory=list)  # one summary line per Terraform plan
    reused: int = 0  # AI answers taken from the cache
    missing: list[str] = field(default_factory=list)  # checks with no tool installed
    errors: list[str] = field(default_factory=list)  # checks that ran and broke
