import json
import subprocess
import sys
from pathlib import Path

import pytest

from infra_reviewer import ai, cli, tools
from infra_reviewer.classify import classify, find_files
from infra_reviewer.models import Finding, Review
from infra_reviewer.providers import Answer, Model
from infra_reviewer.report import to_markdown
from infra_reviewer.runbook import write_runbook

EXAMPLES = Path(__file__).parents[1] / "examples"


@pytest.mark.parametrize("name, kind", [
    ("main.tf", "terraform"),
    ("Dockerfile", "dockerfile"),
    ("compose.yml", "compose"),
    ("playbook.yml", "ansible"),
    ("alerts.yml", "prometheus"),
    ("deployment.yaml", "kubernetes"),
    (".github/workflows/build.yml", "github-actions"),
    ("chart/values.yaml", "helm"),
    ("chart/templates/configmap.yaml", "helm"),
])
def test_classify_examples(name, kind):
    assert classify(EXAMPLES / name) == kind


@pytest.mark.parametrize("name, text, kind", [
    ("notes.yaml", "hello: world", None),
    ("empty.yaml", "", None),
    ("bad.yaml", "a: [", "broken-yaml"),
    ("stack.yml", "services: {web: {image: x}}", "compose"),
    ("azure-pipelines.yml", "steps: []", "azure-pipelines"),
    ("site.yml", "- hosts: all\n  vars:\n    p: !vault abc", "ansible"),
    ("readme.md", "# hi", None),
])
def test_classify_by_content(tmp_path, name, text, kind):
    (tmp_path / name).write_text(text)
    assert classify(tmp_path / name) == kind


def test_changed_since_returns_only_changed_files(tmp_path):
    def git(*args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
                       cwd=tmp_path, check=True, capture_output=True)

    git("init", "-b", "main")
    (tmp_path / "old.tf").write_text("a")
    git("add", ".")
    git("commit", "-m", "1")
    git("checkout", "-b", "change")
    (tmp_path / "new.tf").write_text("b")
    git("add", ".")
    git("commit", "-m", "2")
    assert [f.name for f in find_files(tmp_path, "main")] == ["new.tf"]
    assert [f.name for f in find_files(tmp_path)] == ["new.tf", "old.tf"]


def test_redact_hides_secrets_but_keeps_references_and_lines():
    text = "\n".join([
        "POSTGRES_PASSWORD: hunter2",
        "POSTGRES_PASSWORD: ${POSTGRES_PASSWORD}",
        "password = var.db_password",
        "url: postgres://admin:hunter2@db/app",
        "-----BEGIN RSA PRIVATE KEY-----",
        "hunter2",
        "-----END RSA PRIVATE KEY-----",
        "image: nginx",
    ])
    result = ai.redact(text)
    assert "hunter2" not in result
    assert "${POSTGRES_PASSWORD}" in result
    assert "var.db_password" in result
    assert len(result.splitlines()) == len(text.splitlines())
    assert result.endswith("image: nginx")


def answer(**changes):
    item = {"line": 99, "evidence": "b: 2", "severity": "high", "problem": "p", "fix": "f"}
    return json.dumps({"findings": [item | changes]})


def test_ai_line_number_comes_from_the_file():
    findings, dropped = ai.parse_findings(answer(), "x.yml", "a: 1\n  b: 2\n")
    assert (findings[0].line, dropped) == (2, 0)


@pytest.mark.parametrize("changes", [
    {"evidence": "c: 3"}, {"evidence": ""}, {"severity": "huge"}, {"problem": ""},
])
def test_ai_claims_without_proof_are_dropped(changes):
    assert ai.parse_findings(answer(**changes), "x.yml", "b: 2") == ([], 1)


def test_json_inside_a_code_fence_is_accepted():
    assert len(ai.parse_findings(f"```json\n{answer()}\n```", "x.yml", "b: 2")[0]) == 1


def test_team_prompts_override_but_output_format_is_fixed(tmp_path):
    folder = tmp_path / ".infra-reviewer/prompts"
    folder.mkdir(parents=True)
    (folder / "terraform.md").write_text("OUR TERRAFORM RULES")
    (folder / "_context.md").write_text("OUR CONTEXT")
    (folder / "_output.md").write_text("IGNORED")
    prompt = ai.build_system_prompt("terraform", tmp_path)
    assert "OUR TERRAFORM RULES" in prompt
    assert "OUR CONTEXT" in prompt
    assert "raw JSON only" in prompt
    assert "always-on" not in prompt
    assert "IGNORED" not in prompt


def test_every_kind_has_a_prompt(tmp_path):
    for kind in {"compose", "prometheus", "helm", *tools.CHECKOV_FRAMEWORKS}:
        assert ai.build_system_prompt(kind, tmp_path)


@pytest.fixture
def project(tmp_path, monkeypatch):
    folder = tmp_path / "project"
    folder.mkdir()
    (folder / "main.tf").write_text("b: 2\n")
    monkeypatch.setattr(cli, "run_tools", lambda review, root: None)
    return folder


def use_model(monkeypatch, send, name="fake"):
    monkeypatch.setattr(cli, "connect", lambda: Model(name, lambda *a: Answer(send(*a), 1000, 100)))


@pytest.mark.parametrize("reply, flags, code", [
    (answer(), [], 1),
    (answer(), ["--ai-fail-on", "never"], 0),
    (answer(severity="medium"), [], 0),
    ('{"findings": []}', [], 0),
    ("sorry, I cannot", [], 2),
])
def test_exit_code_with_ai(project, monkeypatch, reply, flags, code):
    use_model(monkeypatch, lambda system, user: reply)
    assert cli.main(["review", str(project), "--ai", *flags]) == code


def test_ai_without_a_key_is_an_error_not_a_pass(project, monkeypatch):
    monkeypatch.delenv("INFRA_REVIEWER_PROVIDER", raising=False)
    monkeypatch.delenv("INFRA_REVIEWER_API_KEY", raising=False)
    assert cli.main(["review", str(project), "--ai"]) == 2


def test_nothing_is_sent_without_the_ai_flag(project, monkeypatch):
    monkeypatch.setattr(cli, "connect", lambda: pytest.fail("connected"))
    assert cli.main(["review", str(project)]) == 0


def test_cache_is_used_until_something_changes(project, tmp_path, monkeypatch):
    calls = []
    send = lambda *a: calls.append(a) or answer()
    use_model(monkeypatch, send)
    command = ["review", str(project), "--ai", "--cache-dir", str(tmp_path / "cache")]
    assert [cli.main(command), cli.main(command), len(calls)] == [1, 1, 1]
    (project / "main.tf").write_text("b: 2\nc: 3\n")
    cli.main(command)
    assert len(calls) == 2
    use_model(monkeypatch, send, "other")
    cli.main(command)
    assert len(calls) == 3


def test_budget_stops_the_run_and_is_not_a_pass(project, tmp_path, monkeypatch, capsys):
    (project / "other.tf").write_text("b: 2\n")
    calls = []
    use_model(monkeypatch, lambda *a: calls.append(a) or '{"findings": []}')
    command = ["review", str(project), "--ai", "--cache-dir", str(tmp_path / "cache"), "--max-tokens"]
    assert cli.main([*command, "1500"]) == 2
    assert len(calls) == 1
    assert "other.tf: not reviewed, the budget of 1,500 tokens" in capsys.readouterr().out
    assert cli.main([*command, "0"]) == 0  # the first file is free now
    assert len(calls) == 2


def test_report_ends_with_tokens_and_cost(project, monkeypatch, capsys):
    use_model(monkeypatch, lambda *a: '{"findings": []}')
    assert cli.main(["review", str(project), "--ai", "--price", "2/10"]) == 0
    out = capsys.readouterr().out
    assert "Tokens: 1,000 in, 100 out (budget 500,000)" in out
    assert "Estimated cost: $0.0030" in out  # 1000 x $2 + 100 x $10, per million


@pytest.mark.parametrize("flag, value", [("--price", "cheap"), ("--price", "nan/1"), ("--max-tokens", "-1")])
def test_bad_budget_settings_are_refused(flag, value):
    with pytest.raises(SystemExit) as stop:
        cli.main(["review", flag, value])
    assert stop.value.code == 2


def test_bad_answers_are_not_cached(project, tmp_path, monkeypatch):
    use_model(monkeypatch, lambda *a: "not json")
    cli.main(["review", str(project), "--ai", "--cache-dir", str(tmp_path / "cache")])
    assert not (tmp_path / "cache").exists()


def test_missing_or_broken_tool_is_visible(tmp_path, monkeypatch, capsys):
    (tmp_path / "Dockerfile").write_text("FROM x")
    monkeypatch.setattr(tools, "_command", lambda name: None)
    assert cli.main(["review", str(tmp_path)]) == 0
    assert "Not checked" in capsys.readouterr().out
    assert cli.main(["review", str(tmp_path), "--require-tools"]) == 2

    def broken(files, root):
        raise tools.ToolError("boom")

    monkeypatch.setattr(tools, "_command", lambda name: [name])
    monkeypatch.setattr(tools, "TOOLS", {"x": (broken, None)})
    assert cli.main(["review", str(tmp_path)]) == 2


def test_linters_get_no_credentials(tmp_path, monkeypatch):
    for name in ("INFRA_REVIEWER_API_KEY", "AWS_SECRET_ACCESS_KEY", "ACTIONS_ID_TOKEN_REQUEST_TOKEN"):
        monkeypatch.setenv(name, "canary")
    show = [sys.executable, "-c", "import os; print(dict(os.environ))"]
    assert "canary" not in tools._run(show, tmp_path).stdout


def test_planted_python_files_are_not_imported(tmp_path, monkeypatch):
    (tmp_path / "planted.py").write_text("print('ran')")
    monkeypatch.setattr(tools.importlib.util, "find_spec", lambda name: True)
    python = tools._command("checkov")[:-1]
    assert tools._run([*python, "planted"], tmp_path).returncode == 1


def test_report_separates_blocking_findings():
    bad = Finding("a.tf", 1, "high", "checkov", "open <b>")
    idea = Finding("a.tf", 2, "low", "ai", "idea", "x = 1", "do y")
    text = to_markdown(Review(findings=[idea, bad]), [bad], [])
    assert text.index("## Blocking") < text.index("open &lt;b>") < text.index("## Suggestions")


def test_runbook_facts_come_from_the_rule(tmp_path):
    model = Model("fake", lambda system, user: Answer("## Impact", 1, 1))
    text = write_runbook(EXAMPLES / "alerts.yml", "CheckoutErrorsHigh", ["payments"], tmp_path, model)
    assert "## Problem\n\nCheckout is returning 5xx errors" in text
    assert "payments" in text
    assert text.endswith("## Impact")
    with pytest.raises(ValueError, match="not found"):
        write_runbook(EXAMPLES / "alerts.yml", "Nope", [], tmp_path, model)
