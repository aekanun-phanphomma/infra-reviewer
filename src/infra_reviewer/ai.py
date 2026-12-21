"""Ask an LLM for the judgement calls, and keep only claims backed by a real line."""
import hashlib
import json
import re
import sys
from importlib import resources
from pathlib import Path

from .context import Context, build_context
from .config import own_path
from .models import AI_SEVERITIES, Finding, Review
from .providers import Model, ProviderError

MAX_CHARS = 100_000
OVERRIDES = Path(".infra-reviewer/prompts")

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
    return (resources.files("infra_reviewer") / "prompts" / f"{name}.md").read_text(encoding="utf-8")


def load_prompt(name: str, root: Path) -> str:
    """The team's own .md file wins over the built-in one."""
    own = own_path(root, OVERRIDES / f"{name}.md")
    return own.read_text(encoding="utf-8") if own and own.is_file() else _built_in(name)


def build_system_prompt(kind: str, root: Path) -> str:
    parts = [load_prompt("_base", root), load_prompt(kind, root)]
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


def user_message(name: str, context: Context) -> str:
    """The reviewed file first, then related files. Secrets in all of them are redacted."""
    parts = [f"File: {name}"]
    if context.changed:
        parts.append(f"Changed lines: {_ranges(context.changed)}")
    parts.append(context.text)
    for other, body in context.related:
        lines = redact(body).removesuffix("\n").split("\n")
        numbered = "\n".join(f"{n}: {line}" for n, line in enumerate(lines, 1))
        parts.append(f"Related file, context only: {other}\n\n{numbered}")
    return "\n\n".join(parts)


def run_ai(review: Review, root: Path, model: Model, budget: int, cache: Path | None = None,
           base: str | None = None) -> None:
    """Review each file. Stop asking once `budget` tokens would be passed (0 = no limit).

    With `base` (a git ref), large files are sent as their changes since `base` plus related files.
    """
    for path, kind in review.files.items():
        if kind == "broken-yaml":
            continue
        name = path.relative_to(root).as_posix()
        text = redact(path.read_text(encoding="utf-8", errors="replace"))
        context = build_context(root, path, kind, text, base)
        if len(context.text) > MAX_CHARS:
            review.errors.append(f"ai: {name} is too large to review ({len(context.text)} characters)")
            continue
        system, user = build_system_prompt(kind, root), user_message(name, context)
        saved = _cache_file(cache, model, system, user) if cache else None
        hit = saved and saved.is_file()
        needed = model.input_tokens + model.output_tokens + len(system + user) // 4  # ~4 chars a token
        if budget and not hit and needed > budget:
            review.errors.append(f"ai: {name}: not reviewed, the budget of {budget:,} tokens is used up")
            continue
        try:
            answer = saved.read_text(encoding="utf-8") if hit else model.ask(system, user)
            findings, dropped = parse_findings(answer, name, text, context.shown)
            if hit:
                review.reused += 1
            elif saved:
                cache.mkdir(parents=True, exist_ok=True)
                saved.write_text(answer, encoding="utf-8")
        except ProviderError as error:
            review.errors.append(f"ai: {name}: {error}")
            continue
        except (ValueError, KeyError, TypeError, AttributeError):
            review.errors.append(f"ai: {name}: the answer was not in the expected JSON format")
            continue
        review.findings += findings
        if dropped:
            print(f"ai: {name}: dropped {dropped} finding(s) with no matching line", file=sys.stderr)
