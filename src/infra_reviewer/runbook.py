"""Draft a runbook from a Prometheus alert. Facts come from the rule, steps from the LLM."""
from pathlib import Path

from .ai import load_prompt, redact
from .classify import load_yaml
from .providers import Model


def find_alert(path: Path, name: str) -> dict:
    for doc in load_yaml(path.read_text(encoding="utf-8")):
        for group in doc.get("groups", []):
            for rule in group.get("rules", []):
                if rule.get("alert") == name:
                    return rule
    raise ValueError(f"alert {name!r} not found in {path}")


def write_runbook(path: Path, name: str, dependencies: list[str], root: Path, model: Model) -> str:
    rule = find_alert(path, name)
    notes = rule.get("annotations") or {}
    facts = "\n".join([
        f"# Runbook: {name}",
        "",
        "> Draft written by an LLM. Have an engineer check it before you rely on it.",
        "",
        "## Problem",
        "",
        str(notes.get("description") or notes.get("summary") or name),
        "",
        f"- Fires when: `{' '.join(str(rule['expr']).split())}`",
        f"- For: {rule.get('for', '0s')}",
        f"- Known dependencies: {', '.join(dependencies) or 'none given'}",
    ])
    facts = redact(facts)
    return facts + "\n\n" + model.ask(load_prompt("_runbook", root), facts)
