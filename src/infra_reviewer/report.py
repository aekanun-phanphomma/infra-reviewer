import json
from urllib.parse import quote
from collections import Counter

from .models import SEVERITIES, Finding, Review
from .providers import Model
from .suppress import describe

DECISIONS = {0: "passed", 1: "blocked", 2: "incomplete"}
SARIF_LEVEL = {"critical": "error", "high": "error", "medium": "warning", "low": "note"}


def _inline(text: str) -> str:
    """One line, with no raw HTML, links, images or @mentions when shown on GitHub."""
    text = " ".join(text.split()).replace("<", "&lt;").replace("@", "@\u200b")
    return text.replace("](", "]\u200b(")


def describe_usage(
    model: Model, reused: int, budget: int, price: tuple[float, float] | None,
) -> list[str]:
    limit = f"budget {budget:,}" if budget else "no budget"
    lines = [
        f"Model: {model.id}",
        f"Tokens: {model.input_tokens:,} in, {model.output_tokens:,} out ({limit})",
        f"Answers reused from the cache: {reused}",
    ]
    if price:
        cost = (model.input_tokens * price[0] + model.output_tokens * price[1]) / 1_000_000
        lines.append(f"Estimated cost: ${cost:.4f}, at ${price[0]:g} in and ${price[1]:g} out per million")
    return lines


def _where(f: Finding) -> str:
    place = f.resource if f.resource else f"{f.file}:{f.line}"
    return _inline(place).replace("`", "'")


def to_markdown(review: Review, blocking: list[Finding], ai_usage: list[str]) -> str:
    out = [
        "# Infra review",
        "",
        f"{len(review.files)} files, {len(review.findings)} findings, {len(blocking)} blocking. "
        f"AI review: {'on' if ai_usage else 'off'}.",
    ]
    envs = Counter(f.environment for f in review.findings if f.environment)
    if envs:
        out.append("Environments with findings: " + ", ".join(
            f"{_inline(e)} ({n})" for e, n in sorted(envs.items())) + ".")
    if review.plans:
        out += ["", "## Terraform plan", "", *(f"- {_inline(p)}" for p in review.plans)]
    ranked = sorted(
        review.findings, key=lambda f: (-SEVERITIES.index(f.severity), f.file, f.line))
    for title, group in (
        ("Blocking", [f for f in ranked if f in blocking]),
        ("Suggestions", [f for f in ranked if f not in blocking]),
    ):
        if group:
            out += ["", f"## {title}", ""]
        for f in group:
            out.append(f"- **{f.severity}** `{_where(f)}` [{f.source}] {_inline(f.problem)}")
            if f.evidence:
                out.append(f"  - Line: `` {f.evidence.replace('``', '')} ``")
            if f.fix:
                out.append(f"  - Fix: {_inline(f.fix)}")
    if review.suppressed:
        out += ["", "## Accepted (suppressed)", ""]
        out += [f"- {f.severity} `{_where(f)}` [{f.source}] {_inline(f.problem)}"
                f" — {_inline(describe(e))}" for f, e in review.suppressed]
    if review.expired:
        out += ["", "## Expired suppressions (no longer accepted)", "",
                *(f"- {_inline(e)}" for e in review.expired)]
    if any(f.source != "ai" for f in review.findings):
        out += ["", "To accept one finding, add its fingerprint to `.infra-reviewer/suppressions.yaml`"
                " with a reason, an owner and an end date. Fingerprints are in the JSON and SARIF reports."]
    if review.missing:
        out += ["", "## Not checked (tool not installed)", "", *(f"- {m}" for m in review.missing)]
    if review.errors:
        out += ["", "## Checks that failed to run", "", *(f"- {_inline(e)}" for e in review.errors)]
    if ai_usage:
        out += ["", "## AI usage", "", *(f"- {_inline(line)}" for line in ai_usage)]
    return "\n".join(out) + "\n"


def _finding(f: Finding, blocking: list[Finding] | None = None) -> dict:
    data = {
        "fingerprint": f.fingerprint, "severity": f.severity, "source": f.source, "rule": f.rule,
        "file": f.file, "line": f.line, "resource": f.resource, "environment": f.environment,
        "problem": f.problem, "evidence": f.evidence, "fix": f.fix,
    }
    if blocking is not None:
        data["blocking"] = f in blocking
    return data


def to_json(review: Review, blocking: list[Finding], code: int) -> str:
    return json.dumps({
        "format": 1,
        "decision": DECISIONS[code],
        "files": len(review.files),
        "plans": review.plans,
        "findings": [_finding(f, blocking) for f in review.findings],
        "suppressed": [_finding(f) | {"suppression": {k: str(v) for k, v in e.items()}}
                       for f, e in review.suppressed],
        "expired_suppressions": review.expired,
        "not_checked": review.missing,
        "errors": review.errors,
    }, indent=2) + "\n"


def _result(f: Finding, entry: dict | None = None, prefix: str = "") -> dict:
    rule = f"{f.source}/{f.rule}" if f.rule else f.source
    message = f.problem + (f" ({f.resource})" if f.resource else "") + (f" Fix: {f.fix}" if f.fix else "")
    result = {
        "ruleId": rule,
        "level": SARIF_LEVEL[f.severity],
        "message": {"text": message},
        "locations": [{"physicalLocation": {
            "artifactLocation": {"uri": quote(prefix + f.file)},
            "region": {"startLine": f.line},
        }}],
        "partialFingerprints": {"infraReviewer/v1": f.fingerprint},
        "properties": {"severity": f.severity, "source": f.source,
                       **({"resource": f.resource} if f.resource else {}),
                       **({"environment": f.environment} if f.environment else {})},
    }
    if entry:
        result["suppressions"] = [{"kind": "external", "justification": describe(entry)}]
    return result


def to_sarif(review: Review, version: str, prefix: str = "") -> str:
    """SARIF 2.1.0, for GitHub code scanning. `prefix` makes paths relative to the repository."""
    results = ([_result(f, None, prefix) for f in review.findings]
               + [_result(f, e, prefix) for f, e in review.suppressed])
    rules = sorted({r["ruleId"] for r in results})
    return json.dumps({
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [{
            "tool": {"driver": {
                "name": "infra-reviewer", "version": version,
                "informationUri": "https://github.com/aekanun-phanphomma/infra-reviewer",
                "rules": [{"id": r} for r in rules],
            }},
            "results": results,
        }],
    }, indent=2) + "\n"
