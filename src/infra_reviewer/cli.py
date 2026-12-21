"""Exit codes: 0 passed, 1 blocking findings, 2 the review could not be completed."""
import argparse
import dataclasses
import hashlib
import subprocess
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from .ai import run_ai
from .classify import classify, find_files
from .config import LEVELS, Config, load_config
from .models import SEVERITIES, Finding, Review
from .plan import read_plan, review_plan
from .providers import connect
from .report import describe_usage, to_json, to_markdown, to_sarif
from .runbook import write_runbook
from .suppress import apply_suppressions, load_suppressions
from .tools import run_tools


def _rank(level: str) -> int:
    return len(SEVERITIES) if level == "never" else SEVERITIES.index(level)


def blocks(finding: Finding, tools_level: str, ai_level: str, config: Config | None = None) -> bool:
    """A critical always blocks. The config can make an environment stricter, never looser,
    because a pull request can edit the config it is reviewed with."""
    if finding.severity == "critical":
        return True
    rules = (config.gate.get(finding.environment, {}) if config and finding.environment else {})
    key, level = ("ai_fail_on", ai_level) if finding.source == "ai" else ("fail_on", tools_level)
    level = min(level, rules.get(key, level), key=_rank)
    return SEVERITIES.index(finding.severity) >= _rank(level)


def _anchor(finding: Finding, root: Path) -> Finding:
    """Give a finding that quotes no line a hash of its line, so two problems on two lines
    never share a fingerprint. The line itself (maybe a secret) is not kept."""
    if finding.evidence or finding.resource or finding.anchor:
        return finding
    try:
        lines = (root / finding.file).read_text(encoding="utf-8", errors="replace").split("\n")
        text = " ".join(lines[finding.line - 1].split())
    except (OSError, IndexError):
        return finding
    return dataclasses.replace(finding, anchor=hashlib.sha256(text.encode()).hexdigest()[:16])


def _repo_prefix(root: Path) -> str:
    """Where root is inside its git repository, so SARIF paths match the repository's."""
    try:
        top = subprocess.run(["git", "-C", str(root), "rev-parse", "--show-toplevel"],
                             capture_output=True, text=True, check=True).stdout.strip()
        rel = root.resolve().relative_to(Path(top).resolve()).as_posix()
    except (subprocess.CalledProcessError, FileNotFoundError, ValueError):
        return ""
    return "" if rel == "." else rel + "/"


def _rel(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root).as_posix()
    except ValueError:
        return path.name


def _version() -> str:
    try:
        return version("infra-reviewer")
    except PackageNotFoundError:
        return "0"


def price(text: str) -> tuple[float, float]:
    into, out = map(float, text.split("/"))
    if not (0 <= into < float("inf") and 0 <= out < float("inf")):
        raise ValueError
    return into, out


def token_budget(text: str) -> int:
    if int(text) < 0:
        raise ValueError
    return int(text)


def review_command(args) -> int:
    target = args.path.resolve()
    if not target.exists():
        raise ValueError(f"no such path: {args.path}")
    root = target.parent if target.is_file() else target
    # Settings and plans first, so a mistake in them fails before anything is sent anywhere
    config = load_config(root)
    suppressions = load_suppressions(root)
    plans = [(p.resolve(), read_plan(p)) for p in args.plan]
    if args.environment and config.environments and args.environment not in config.environments:
        raise ValueError(f"--environment {args.environment} is not in .infra-reviewer/config.yaml")
    model = connect() if args.ai else None
    kinds = {f: classify(f) for f in find_files(target, args.changed_since)}
    review = Review(files={f: k for f, k in kinds.items() if k},
                    others=[f for f, k in kinds.items() if not k and f.resolve() not in {p for p, _ in plans}])
    for file, kind in review.files.items():
        if kind == "broken-yaml":
            review.findings.append(Finding(
                file.relative_to(root).as_posix(), 1, "high", "yaml", "Not valid YAML"))
    for path, data in plans:
        name = _rel(path, root)
        env = args.environment or config.environment(name)
        limit = config.gate.get(env, {}).get("max_changes") if env else None
        found, summary = review_plan(data, name, env, limit, config.stateful_types)
        review.findings += found
        review.plans.append(summary)
    run_tools(review, root)
    if model:
        run_ai(review, root, model, args.max_tokens, args.cache_dir, args.changed_since,
               environment_of=lambda name: args.environment or config.environment(name),
               reviewers=config.reviewers, verify=config.verify)
    review.findings = [
        _anchor(f if f.environment else dataclasses.replace(
            f, environment=args.environment or config.environment(f.file)), root)
        for f in review.findings
    ]
    apply_suppressions(review, suppressions)
    blocking = [f for f in review.findings if blocks(f, args.fail_on, args.ai_fail_on, config)]
    usage = describe_usage(model, review.reused, args.max_tokens, args.price) if model else []
    if blocking:
        code = 1
    else:
        code = 2 if review.errors or (args.require_tools and review.missing) else 0
    report = to_markdown(review, blocking, usage)
    print(report)
    if args.output:
        args.output.write_text(report, encoding="utf-8")
    if args.json:
        args.json.write_text(to_json(review, blocking, code), encoding="utf-8")
    if args.sarif:
        args.sarif.write_text(to_sarif(review, _version(), _repo_prefix(root)), encoding="utf-8")
    return code


def runbook_command(args) -> int:
    print(write_runbook(args.rules, args.alert, args.depends_on, Path.cwd(), connect()))
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="infra-reviewer", description=__doc__)
    commands = parser.add_subparsers(required=True)

    review = commands.add_parser("review", help="review a folder or one file")
    review.add_argument("path", type=Path, nargs="?", default=Path("."))
    review.add_argument("--ai", action="store_true", help="also send files to the LLM")
    review.add_argument("--changed-since", metavar="REF", help="only files changed since this git ref")
    review.add_argument("--fail-on", choices=LEVELS, default="medium", help="level that blocks, for tools")
    review.add_argument("--ai-fail-on", choices=LEVELS, default="high", help="level that blocks, for AI")
    review.add_argument("--require-tools", action="store_true", help="fail if a needed tool is missing")
    review.add_argument("--max-tokens", type=token_budget, default=500_000, metavar="N",
                        help="AI token budget for one run, 0 for no limit (default: %(default)s)")
    review.add_argument("--price", type=price, metavar="IN/OUT",
                        help="USD per million tokens, such as 0.10/0.50, to show the cost")
    review.add_argument("--cache-dir", type=Path, help="reuse AI answers for files that did not change")
    review.add_argument("--output", type=Path, help="also write the report to this file")
    review.add_argument("--json", type=Path, metavar="FILE", help="also write the result as JSON")
    review.add_argument("--sarif", type=Path, metavar="FILE",
                        help="also write SARIF 2.1.0, for code scanning dashboards")
    review.add_argument("--plan", type=Path, action="append", default=[], metavar="FILE",
                        help="a plan from `terraform show -json plan.out`; may be repeated")
    review.add_argument("--environment", metavar="NAME",
                        help="the environment of everything reviewed, instead of the config's path map")
    review.set_defaults(run=review_command)

    runbook = commands.add_parser("runbook", help="draft a runbook from a Prometheus alert")
    runbook.add_argument("rules", type=Path)
    runbook.add_argument("--alert", required=True)
    runbook.add_argument("--depends-on", action="append", default=[], metavar="SERVICE")
    runbook.set_defaults(run=runbook_command)

    args = parser.parse_args(argv)
    try:
        return args.run(args)
    except subprocess.CalledProcessError as error:
        print(f"error: {error.stderr.strip()}", file=sys.stderr)
    except Exception as error:  # a crash must not look like "passed" or "findings"
        print(f"error: {type(error).__name__}: {error}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
