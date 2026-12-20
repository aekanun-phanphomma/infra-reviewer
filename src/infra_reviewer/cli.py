"""Exit codes: 0 passed, 1 blocking findings, 2 the review could not be completed."""
import argparse
import subprocess
import sys
from pathlib import Path

from .ai import run_ai
from .classify import classify, find_files
from .models import SEVERITIES, Finding, Review
from .providers import connect
from .report import describe_usage, to_markdown
from .runbook import write_runbook
from .tools import run_tools

LEVELS = (*SEVERITIES, "never")


def blocks(finding: Finding, tools_level: str, ai_level: str) -> bool:
    level = ai_level if finding.source == "ai" else tools_level
    return level != "never" and SEVERITIES.index(finding.severity) >= SEVERITIES.index(level)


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
    model = connect() if args.ai else None  # first, so a wrong setup fails at once
    kinds = {f: classify(f) for f in find_files(target, args.changed_since)}
    root = target.parent if target.is_file() else target
    review = Review(files={f: k for f, k in kinds.items() if k})
    for file, kind in review.files.items():
        if kind == "broken-yaml":
            review.findings.append(Finding(
                file.relative_to(root).as_posix(), 1, "high", "yaml", "Not valid YAML"))
    run_tools(review, root)
    if model:
        run_ai(review, root, model, args.max_tokens, args.cache_dir)
    blocking = [f for f in review.findings if blocks(f, args.fail_on, args.ai_fail_on)]
    usage = describe_usage(model, review.reused, args.max_tokens, args.price) if model else []
    report = to_markdown(review, blocking, usage)
    print(report)
    if args.output:
        args.output.write_text(report, encoding="utf-8")
    if blocking:
        return 1
    return 2 if review.errors or (args.require_tools and review.missing) else 0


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
