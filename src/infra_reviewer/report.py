from .models import SEVERITIES, Finding, Review
from .providers import Model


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


def to_markdown(review: Review, blocking: list[Finding], ai_usage: list[str]) -> str:
    out = [
        "# Infra review",
        "",
        f"{len(review.files)} files, {len(review.findings)} findings, {len(blocking)} blocking. "
        f"AI review: {'on' if ai_usage else 'off'}.",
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
            file = _inline(f.file).replace("`", "'")
            out.append(f"- **{f.severity}** `{file}:{f.line}` [{f.source}] {_inline(f.problem)}")
            if f.evidence:
                out.append(f"  - Line: `` {f.evidence.replace('``', '')} ``")
            if f.fix:
                out.append(f"  - Fix: {_inline(f.fix)}")
    if review.missing:
        out += ["", "## Not checked (tool not installed)", "", *(f"- {m}" for m in review.missing)]
    if review.errors:
        out += ["", "## Checks that failed to run", "", *(f"- {_inline(e)}" for e in review.errors)]
    if ai_usage:
        out += ["", "## AI usage", "", *(f"- {_inline(line)}" for line in ai_usage)]
    return "\n".join(out) + "\n"
