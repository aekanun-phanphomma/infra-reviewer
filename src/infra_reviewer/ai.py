"""Ask an LLM for the judgement calls, and keep only claims backed by a real line."""
import dataclasses
import hashlib
import json
import re
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from importlib import resources
from pathlib import Path

from .config import own_path
from .context import Context, build_context
from .models import AI_SEVERITIES, Finding, Review
from .providers import Model, ProviderError

MAX_CHARS = 100_000
MAX_KNOWLEDGE = 30_000
OVERRIDES = Path(".infra-reviewer/prompts")
KNOWLEDGE = Path(".infra-reviewer/knowledge")
# Specialists that look at each file in parallel; "standards" joins when the team has knowledge files
REVIEWERS = ("security", "reliability", "cost")
VERIFY = True  # a last pass that may drop or soften findings, never add or raise them

_SECRET_KEY = re.compile(
    r"""(?ix)^(?P<head>[\s\-"'{,]*[\w.\-]*
        (?:password|passwd|secret|token|api[_-]?key|access[_-]?key|private[_-]?key)
        [\w.\-]*["']?\s*[:=]\s*)
        (?P<value>\S.*)$"""
)
_REFERENCE = re.compile(r"""^["']?(\$\{|\$\(|\$\w|\{\{|var\.|local\.|data\.|module\.|!vault)""")
_KNOWN = re.compile(
    r"AKIA[0-9A-Z]{16}|gh[pousr]_\w{20,}|github_pat_\w{20,}|sk-[\w-]{20,}"
    r"|(?<=://)[^/\s:@$]+:[^@\s$]+(?=@)"
)


def redact(text: str) -> str:
    """Best-effort removal of secrets. Keeps the number of lines unchanged."""
    lines, in_key = [], False
    for line in text.split("\n"):
        starts_key = "-----BEGIN" in line and "PRIVATE KEY" in line
        if starts_key or in_key:
            in_key = "-----END" not in line
            lines.append("[REDACTED]")
            continue
        match = _SECRET_KEY.match(line)
        if match and not _REFERENCE.match(match["value"]):
            line = match["head"] + "[REDACTED]"
        lines.append(_KNOWN.sub("[REDACTED]", line))
    return "\n".join(lines)


def _built_in(name: str) -> str:
    folder = resources.files("infra_reviewer") / "prompts"
    for part in f"{name}.md".split("/"):
        folder = folder / part
    return folder.read_text(encoding="utf-8")


def load_prompt(name: str, root: Path) -> str:
    """The team's own .md file wins over the built-in one."""
    own = own_path(root, OVERRIDES / f"{name}.md")
    return own.read_text(encoding="utf-8") if own and own.is_file() else _built_in(name)


def load_knowledge(root: Path) -> str:
    """The team's standards (naming, tagging, lessons from incidents) from .infra-reviewer/knowledge/."""
    folder = own_path(root, KNOWLEDGE)
    if not folder or not folder.is_dir():
        return ""
    files = sorted(folder.glob("*.md"))
    if any(f.is_symlink() for f in folder.rglob("*")):
        raise ValueError(f"{KNOWLEDGE}: links are not allowed here")
    text = "\n\n".join(f"## Team standard: {f.stem}\n\n{f.read_text(encoding='utf-8')}" for f in files)
    if len(text) > MAX_KNOWLEDGE:
        raise ValueError(f"{KNOWLEDGE}: over {MAX_KNOWLEDGE:,} characters; keep standards short")
    return text


def build_system_prompt(kind: str, root: Path, reviewer: str = "general",
                        knowledge: str | None = None) -> str:
    """Base rules, the reviewer's lens, the checks for this kind of file, the team's context.

    The `standards` reviewer gets the team's knowledge files in place of the kind's checks.
    """
    parts = [load_prompt("_base", root), load_prompt(f"reviewers/{reviewer}", root)]
    if reviewer == "standards":
        parts.append(load_knowledge(root) if knowledge is None else knowledge)
    else:
        parts.append(load_prompt(kind, root))
    context = own_path(root, OVERRIDES / "_context.md")
    if context and context.is_file():
        parts.append(context.read_text(encoding="utf-8"))
    parts.append(_built_in("_output"))  # not tunable: parse_findings depends on it
    return "\n\n".join(parts)


def parse_findings(answer: str, file: str, text: str,
                   shown: set[int] | None = None) -> tuple[list[Finding], int]:
    """Return findings whose evidence is really in the file, and how many were dropped.

    With `shown`, the quoted line must also be one of the lines the model was sent.
    """
    fenced = re.fullmatch(r"\s*```[\w-]*\n(.*)\n```\s*", answer, re.DOTALL)
    items = json.loads(fenced.group(1) if fenced else answer)["findings"]
    lines = [line.strip() for line in text.split("\n")]
    findings, dropped = [], 0
    for item in items:
        evidence = str(item.get("evidence", "")).strip()
        matches = [n for n, line in enumerate(lines, 1)
                   if evidence and evidence == line and (shown is None or n in shown)]
        if not matches or item.get("severity") not in AI_SEVERITIES or not item.get("problem"):
            dropped += 1
            continue
        claimed = item["line"] if isinstance(item.get("line"), int) else 0
        findings.append(Finding(
            file, min(matches, key=lambda n: abs(n - claimed)), item["severity"], "ai",
            str(item["problem"]), evidence, str(item.get("fix", ""))))
    return findings, dropped


def _cache_file(folder: Path, model: Model, system: str, user: str) -> Path:
    """Any change to the file, the prompts or the model gives a new key."""
    key = json.dumps([model.id, system, user])
    return folder / f"{hashlib.sha256(key.encode()).hexdigest()}.json"


def _ranges(changed: list[tuple[int, int]]) -> str:
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in changed)


def user_message(name: str, context: Context, environment: str = "",
                 known: list[Finding] = (), plans: list[str] = ()) -> str:
    """What the reviewers see: facts about the change first, then the file, then related files.

    Secrets in every file are redacted. `known` are findings other checks already made.
    """
    parts = [f"File: {name}"]
    if environment:
        parts.append(f"Environment: {environment}")
    if plans:
        parts.append("Terraform plan for this change:\n" + "\n".join(f"- {p}" for p in plans))
    if known:
        parts.append("Already reported by other checks, do not repeat:\n" + "\n".join(
            f"- line {f.line}: {' '.join(f.problem.split())[:200]}" for f in known[:30]))
    if context.changed:
        parts.append(f"Changed lines: {_ranges(context.changed)}")
    parts.append(context.text)
    for other, body in context.related:
        lines = redact(body).removesuffix("\n").split("\n")
        numbered = "\n".join(f"{n}: {line}" for n, line in enumerate(lines, 1))
        parts.append(f"Related file, context only: {other}\n\n{numbered}")
    return "\n\n".join(parts)


def merge(found: list[tuple[str, Finding]], label: bool = True) -> list[Finding]:
    """The orchestrator's first step, with no model: one finding per line, the most severe one,
    labelled with every reviewer that saw a problem there."""
    by_line: dict[int, list[tuple[str, Finding]]] = {}
    for reviewer, finding in found:
        by_line.setdefault(finding.line, []).append((reviewer, finding))
    merged = []
    for line in sorted(by_line):
        group = by_line[line]
        _, top = max(group, key=lambda item: AI_SEVERITIES.index(item[1].severity))
        names = ", ".join(sorted({r for r, _ in group}))
        merged.append(dataclasses.replace(top, problem=f"[{names}] {top.problem}") if label else top)
    return merged


def parse_verdict(answer: str, candidates: list[Finding]) -> list[Finding]:
    """Keep what the verifier kept, at its severity if lower. Unlisted findings are dropped."""
    fenced = re.fullmatch(r"\s*```[\w-]*\n(.*)\n```\s*", answer, re.DOTALL)
    kept, seen = [], set()
    for item in json.loads(fenced.group(1) if fenced else answer)["keep"]:
        number = item["id"]
        if type(number) is not int or not 1 <= number <= len(candidates):
            raise ValueError(f"no candidate {number}")
        if number in seen:  # listed twice: keep it once
            continue
        seen.add(number)
        finding = candidates[number - 1]
        severity = item.get("severity", finding.severity)
        if severity in AI_SEVERITIES and AI_SEVERITIES.index(severity) < AI_SEVERITIES.index(finding.severity):
            finding = dataclasses.replace(finding, severity=severity)
        kept.append(finding)
    return kept


def _candidates(findings: list[Finding]) -> str:
    return json.dumps([{"id": n, "line": f.line, "evidence": f.evidence, "severity": f.severity,
                        "problem": f.problem, "fix": f.fix} for n, f in enumerate(findings, 1)], indent=1)


class _Asker:
    """Calls the model through the cache and the token budget, from several threads."""

    def __init__(self, review: Review, model: Model, budget: int, cache: Path | None):
        self.review, self.model, self.budget, self.cache = review, model, budget, cache
        self.lock = threading.Lock()
        self.pending: list[tuple[Path, str]] = []

    def __call__(self, name: str, system: str, user: str) -> str | None:
        saved = _cache_file(self.cache, self.model, system, user) if self.cache else None
        if saved and saved.is_file():
            with self.lock:
                self.review.reused += 1
            return saved.read_text(encoding="utf-8")
        with self.lock:
            used = self.model.input_tokens + self.model.output_tokens
            if self.budget and used + len(system + user) // 4 > self.budget:  # ~4 chars a token
                self.review.errors.append(
                    f"ai: {name}: not reviewed, the budget of {self.budget:,} tokens is used up")
                return None
        try:
            answer = self.model.ask(system, user)
        except ProviderError as error:
            with self.lock:
                self.review.errors.append(f"ai: {name}: {error}")
            return None
        if saved:
            self.pending.append((saved, answer))  # written only once the answer has been read
        return answer


def run_ai(review: Review, root: Path, model: Model, budget: int, cache: Path | None = None,
           base: str | None = None, environment_of=lambda name: "",
           reviewers: tuple[str, ...] | None = None, verify: bool | None = None) -> None:
    """Each file goes to every reviewer at once; the orchestrator merges and verifies the results.

    With `base` (a git ref), large files are sent as their changes since `base` plus related files.
    """
    reviewers = list(dict.fromkeys(REVIEWERS if reviewers is None else reviewers))
    verify = VERIFY if verify is None else verify
    try:
        knowledge = load_knowledge(root)
    except (ValueError, OSError) as error:
        review.errors.append(f"ai: {error}")
        knowledge = ""
    if knowledge and "standards" not in reviewers:
        reviewers.append("standards")
    for reviewer in list(reviewers):
        try:
            load_prompt(f"reviewers/{reviewer}", root)
        except (FileNotFoundError, ValueError):
            review.errors.append(f"ai: no prompt for the reviewer {reviewer!r}; add "
                                 f"{OVERRIDES.as_posix()}/reviewers/{reviewer}.md")
            reviewers.remove(reviewer)
    if not reviewers:
        return
    label = len(reviewers) > 1
    ask = _Asker(review, model, budget, cache)
    known_by_file: dict[str, list[Finding]] = {}
    for f in review.findings:
        known_by_file.setdefault(f.file, []).append(f)
    for path, kind in review.files.items():
        if kind == "broken-yaml":
            continue
        name = path.relative_to(root).as_posix()
        text = redact(path.read_text(encoding="utf-8", errors="replace"))
        context = build_context(root, path, kind, text, base)
        if len(context.text) > MAX_CHARS:
            review.errors.append(f"ai: {name} is too large to review ({len(context.text)} characters)")
            continue
        user = user_message(name, context, environment_of(name), known_by_file.get(name, []),
                            review.plans if kind == "terraform" else [])
        prompts = [(r, build_system_prompt(kind, root, r, knowledge)) for r in reviewers]
        with ThreadPoolExecutor(max_workers=len(prompts)) as pool:
            jobs = [(r, pool.submit(ask, f"{name} ({r})" if label else name, system, user))
                    for r, system in prompts]
            answers = [(r, job.result()) for r, job in jobs]
        found, dropped, broken = [], 0, False
        for reviewer, answer in answers:
            if answer is None:
                broken = True
                continue
            try:
                findings, lost = parse_findings(answer, name, text, context.shown)
            except (ValueError, KeyError, TypeError, AttributeError):
                who = f"{name} ({reviewer})" if label else name
                review.errors.append(f"ai: {who}: the answer was not in the expected JSON format")
                ask.pending = [(s, a) for s, a in ask.pending if a is not answer]
                broken = True
                continue
            found += [(reviewer, f) for f in findings]
            dropped += lost
        merged = merge(found, label)
        if verify and merged and not broken:
            check = f"{user}\n\nCandidate findings:\n{_candidates(merged)}"
            answer = ask(f"{name} (verify)", load_prompt("_verify", root), check)
            # If the verifier fails, keep the unverified findings: the error already makes
            # the run incomplete, and hiding findings would be worse than showing extra ones.
            if answer is not None:
                try:
                    merged = parse_verdict(answer, merged)
                except (ValueError, KeyError, TypeError, AttributeError):
                    review.errors.append(f"ai: {name} (verify): the answer was not in the expected JSON format")
                    ask.pending = [(s, a) for s, a in ask.pending if a is not answer]
        review.findings += merged
        if dropped:
            print(f"ai: {name}: dropped {dropped} finding(s) with no matching line", file=sys.stderr)
    for saved, answer in ask.pending:
        cache.mkdir(parents=True, exist_ok=True)
        saved.write_text(answer, encoding="utf-8")
