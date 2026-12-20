"""Find files and decide what each one is. Names first, then content. No AI."""
import subprocess
from pathlib import Path

import yaml

SKIP_DIRS = {".git", ".terraform", ".venv", "venv", "node_modules", "__pycache__"}


class _Loader(yaml.SafeLoader):
    """Accept custom tags such as Ansible's !vault without acting on them."""


_Loader.add_multi_constructor("", lambda loader, suffix, node: None)


def load_yaml(text: str) -> list:
    return [doc for doc in yaml.load_all(text, Loader=_Loader) if doc is not None]


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        check=True, capture_output=True, text=True, encoding="utf-8",
    ).stdout


def find_files(root: Path, base: str | None = None) -> list[Path]:
    """All files under root, or only those changed since `base`."""
    if root.is_file():
        return [root]
    if base:
        if base.startswith("-"):
            raise ValueError(f"not a git ref: {base}")
        names = _git(root, "diff", "--name-only", "--relative", "--diff-filter=d", "-z",
                     f"{base}...HEAD", "--")
    else:
        try:
            names = _git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
        except (subprocess.CalledProcessError, FileNotFoundError):
            names = "\0".join(str(p.relative_to(root)) for p in root.rglob("*"))
    files = (root / name for name in names.split("\0") if name)
    return sorted({
        f for f in files
        if f.is_file() and not f.is_symlink()
        and not SKIP_DIRS & set(f.relative_to(root).parts)
    })


def classify(path: Path) -> str | None:
    name, parts = path.name.lower(), path.parts
    if name.endswith(".tf"):
        return "terraform"
    if name == "dockerfile" or name.startswith("dockerfile.") or name.endswith(".dockerfile"):
        return "dockerfile"
    in_chart = any((d / "Chart.yaml").is_file() for d in path.parents)
    if in_chart and path.suffix in {".yaml", ".yml", ".tpl"}:
        return "helm"
    if path.suffix not in {".yaml", ".yml"}:
        return None
    if ".github" in parts and path.parent.name == "workflows":
        return "github-actions"
    if name.startswith("azure-pipelines"):
        return "azure-pipelines"
    if name.startswith(("docker-compose", "compose")):
        return "compose"
    try:
        docs = load_yaml(path.read_text(encoding="utf-8"))
    except (yaml.YAMLError, UnicodeDecodeError):
        return "broken-yaml"
    return _classify_yaml(docs, parts)


def _classify_yaml(docs: list, parts: tuple[str, ...]) -> str | None:
    if not docs:
        return None
    first = docs[0]
    if isinstance(first, list):
        items = [i for i in first if isinstance(i, dict)]
        if any("hosts" in i or "import_playbook" in i for i in items):
            return "ansible"
        if items and "roles" in parts and {"tasks", "handlers"} & set(parts):
            return "ansible"
        return None
    if not isinstance(first, dict):
        return None
    if any(isinstance(d, dict) and "apiVersion" in d and "kind" in d for d in docs):
        return "kubernetes"
    groups = first.get("groups")
    if isinstance(groups, list) and any(isinstance(g, dict) and "rules" in g for g in groups):
        return "prometheus"
    if isinstance(first.get("services"), dict):
        return "compose"
    return None
