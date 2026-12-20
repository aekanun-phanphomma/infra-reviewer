from .models import SEVERITIES, Finding, Review


def _inline(text: str) -> str:
    """One line, with no raw HTML or @mentions when shown on GitHub."""
    return " ".join(text.split()).replace("<", "&lt;").replace("@", "@\u200b")


def to_markdown(review: Review, blocking: list[Finding], ai_ran: bool) -> str:
    out = [
        "# Infra review",
        "",
        f"{len(review.files)} files, {len(review.findings)} findings, {len(blocking)} blocking. "
        f"AI review: {'on' if ai_ran else 'off'}.",
    ]
    ranked = sorted(
        review.findings, key=lambda f: (-SEVERITIES.index(f.severity), f.file, f.line))
    for title, group in (
        ("Blocking", [f for f in ranked if f in blocking]),
        ("Suggestions", [f for f in ranked if f not in blocking]),
    ):
        if group:
            out += ["", f"## {title}", ""]
        for f in group:
            out.append(f"- **{f.severity}** `{f.file}:{f.line}` [{f.source}] {_inline(f.problem)}")
            if f.evidence:
                out.append(f"  - Line: `` {f.evidence.replace('``', '')} ``")
            if f.fix:
                out.append(f"  - Fix: {_inline(f.fix)}")
    if review.missing:
        out += ["", "## Not checked (tool not installed)", "", *(f"- {m}" for m in review.missing)]
    if review.errors:
        out += ["", "## Checks that failed to run", "", *(f"- {_inline(e)}" for e in review.errors)]
    return "\n".join(out) + "\n"
