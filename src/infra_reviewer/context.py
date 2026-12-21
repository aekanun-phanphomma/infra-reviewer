"""What the AI sees with --changed-since: the changed lines, lines around them, related files."""
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .classify import _git, load_yaml

CONTEXT_LINES = 20  # lines shown before and after each change
SMALL_FILE = 200  # a file with fewer lines is sent whole
RELATED_CHARS = 20_000  # all related files of one file together
_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", re.MULTILINE)


@dataclass
class Context:
    text: str  # the reviewed file as the model sees it, with real line numbers
    shown: set[int]  # the line numbers in `text`
    changed: list[tuple[int, int]] = field(default_factory=list)  # empty: no diff, the whole file is sent
    related: list[tuple[str, str]] = field(default_factory=list)  # (name, text), context only


def changed_ranges(root: Path, path: Path, base: str) -> list[tuple[int, int]]:
    """First and last line of each change since `base`. A removal marks the line before it."""
    if base.startswith("-"):
        raise ValueError(f"not a git ref: {base}")
    diff = _git(root, "diff", "--unified=0", "--no-color", "--no-ext-diff",
                f"{base}...HEAD", "--", path.relative_to(root).as_posix())
    ranges = []
    for start, count in _HUNK.findall(diff):
        start, count = int(start), int(count or 1)  # git leaves out ",1"
        ranges.append((max(start, 1), max(start, 1)) if count == 0 else (start, start + count - 1))
    return ranges


def number(lines: list[str], keep: set[int]) -> str:
    """Real line numbers, and "..." wherever lines are left out."""
    out, last = [], 0
    for n in sorted(keep):
        if n > last + 1:
            out.append("...")
        out.append(f"{n}: {lines[n - 1]}")
        last = n
    if last < len(lines):
        out.append("...")
    return "\n".join(out)


def _kinds(path: Path) -> set[str]:
    try:
        docs = load_yaml(path.read_text(encoding="utf-8"))
    except (yaml.YAMLError, UnicodeDecodeError, OSError):
        return set()
    return {str(d.get("kind")) for d in docs if isinstance(d, dict)}


def related_files(root: Path, path: Path, kind: str) -> list[Path]:
    """Values for a chart, Services next to a workload, variables and outputs of a module."""
    folder = path.parent
    if kind == "terraform":
        found = [folder / "variables.tf", folder / "outputs.tf"]
    elif kind == "helm":
        chart = next((d for d in path.parents if (d / "Chart.yaml").is_file()), None)
        found = [chart / "values.yaml"] if chart else []
    elif kind == "kubernetes" and _kinds(path) & {"Deployment", "StatefulSet"}:
        found = [f for f in sorted(folder.iterdir())
                 if f.suffix in {".yaml", ".yml"} and f.is_file() and "Service" in _kinds(f)]
    else:
        found = []
    inside = root.resolve()
    return [f for f in found
            if f != path and f.is_file() and not f.is_symlink() and inside in f.resolve().parents]


def build_context(root: Path, path: Path, kind: str, text: str, base: str | None,
                  around: int = CONTEXT_LINES) -> Context:
    """Whole file without `base`. With it: changed regions of large files, plus related files."""
    lines = text.removesuffix("\n").split("\n")  # like git: \n only, no line after the last
    everything = set(range(1, len(lines) + 1))
    if not base:
        return Context(number(lines, everything), everything)
    changed = changed_ranges(root, path, base)
    if not changed or len(lines) < SMALL_FILE:
        keep = everything
    else:
        keep = {n for start, end in changed
                for n in range(max(1, start - around), min(len(lines), end + around) + 1)}
    related, used = [], 0
    for file in related_files(root, path, kind):
        body = file.read_text(encoding="utf-8", errors="replace")
        if used + len(body) <= RELATED_CHARS:
            related.append((file.relative_to(root).as_posix(), body))
            used += len(body)
    return Context(number(lines, keep), keep, changed, related)
