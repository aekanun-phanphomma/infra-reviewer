"""Team settings in .infra-reviewer/config.yaml. A wrong setting stops the review."""
import fnmatch
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .models import SEVERITIES

FILE = Path(".infra-reviewer/config.yaml")
LEVELS = (*SEVERITIES, "never")
GATE_KEYS = {"fail_on", "ai_fail_on", "max_changes"}


@dataclass
class Config:
    environments: dict[str, list[str]] = field(default_factory=dict)  # name -> path globs
    gate: dict[str, dict] = field(default_factory=dict)  # environment -> overrides
    stateful_types: list[str] = field(default_factory=list)  # extra regexes for plan.py
    reviewers: tuple[str, ...] | None = None  # AI reviewers; None = the built-in set
    verify: bool | None = None  # the AI verifier pass; None = on
    kubernetes_version: str = ""  # target cluster for deprecation checks, such as "v1.33"

    def environment(self, path: str) -> str:
        """The first environment whose glob matches, or "" for none."""
        for name, globs in self.environments.items():
            if any(fnmatch.fnmatchcase(path, g) for g in globs):
                return name
        return ""


def _fail(message: str):
    raise ValueError(f"{FILE}: {message}")


def own_path(root: Path, rel: Path) -> Path | None:
    """`root / rel` if it exists. A link, or a path that leaves root, stops the review.

    Settings, prompts and policies come from the reviewed repository. A link could make
    them read another file, such as /proc/self/environ, into a report or a prompt.
    """
    path, current = root / rel, root
    for part in Path(rel).parts:
        current = current / part
        if current.is_symlink():
            raise ValueError(f"{rel}: links are not allowed here")
    if not path.exists():
        return None
    inside = root.resolve()
    if path.resolve() != inside and inside not in path.resolve().parents:
        raise ValueError(f"{rel}: must stay inside the reviewed folder")
    return path


def load_config(root: Path) -> Config:
    path = own_path(root, FILE)
    if not path:
        return Config()
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        _fail("must be a mapping")
    unknown = set(data) - {"environments", "gate", "stateful_types", "kubernetes", "ai"}
    if unknown:
        _fail(f"unknown setting {', '.join(sorted(unknown))}")
    envs = data.get("environments") or {}
    if not isinstance(envs, dict) or not all(
            isinstance(g, list) and all(isinstance(x, str) for x in g) for g in envs.values()):
        _fail("environments must map each name to a list of path globs")
    gate = data.get("gate") or {}
    if not isinstance(gate, dict):
        _fail("gate must map environment names to settings")
    for env, rules in gate.items():
        if env not in envs:
            _fail(f"gate.{env} names no environment in environments")
        if not isinstance(rules, dict) or set(rules) - GATE_KEYS:
            _fail(f"gate.{env} may only set {', '.join(sorted(GATE_KEYS))}")
        for key in ("fail_on", "ai_fail_on"):
            if key in rules and rules[key] not in LEVELS:
                _fail(f"gate.{env}.{key} must be one of {', '.join(LEVELS)}")
        limit = rules.get("max_changes", 0)
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
            _fail(f"gate.{env}.max_changes must be a whole number")
    types = data.get("stateful_types") or []
    if not isinstance(types, list) or not all(isinstance(t, str) for t in types):
        _fail("stateful_types must be a list of regular expressions")
    for pattern in types:
        try:
            re.compile(pattern)
        except re.error as error:
            _fail(f"stateful_types: {pattern!r}: {error}")
    kubernetes = data.get("kubernetes") or {}
    if not isinstance(kubernetes, dict) or set(kubernetes) - {"target_version"}:
        _fail("kubernetes may only set target_version")
    version = kubernetes.get("target_version", "")
    if version and not (isinstance(version, str) and re.fullmatch(r"v?\d+\.\d+(\.\d+)?", version)):
        _fail('kubernetes.target_version must be a quoted version such as "1.33"')
    if version and not version.startswith("v"):
        version = f"v{version}"
    ai = data.get("ai") or {}
    if not isinstance(ai, dict) or set(ai) - {"reviewers", "verify"}:
        _fail("ai may only set reviewers and verify")
    reviewers = ai.get("reviewers")
    if reviewers is not None and not (
            isinstance(reviewers, list) and reviewers
            and all(isinstance(r, str) and re.fullmatch(r"[a-z][a-z0-9-]*", r) for r in reviewers)):
        _fail("ai.reviewers must be a list of names such as security, reliability, cost")
    if "verify" in ai and not isinstance(ai["verify"], bool):
        _fail("ai.verify must be true or false")
    return Config(environments={str(k): v for k, v in envs.items()}, gate=gate, stateful_types=types,
                  kubernetes_version=version, reviewers=tuple(reviewers) if reviewers else None,
                  verify=ai.get("verify"))
