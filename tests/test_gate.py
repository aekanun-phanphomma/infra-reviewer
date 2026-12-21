"""Phase 1 and 2: fingerprints, suppressions, SARIF/JSON, gitleaks, plans and environments."""
import datetime
import json
from pathlib import Path

import pytest

from infra_reviewer import cli, tools
from infra_reviewer.config import load_config
from infra_reviewer.models import Finding, Review
from infra_reviewer.plan import read_plan, review_plan
from infra_reviewer.report import to_json, to_markdown, to_sarif
from infra_reviewer.suppress import apply_suppressions, load_suppressions

EXAMPLES = Path(__file__).parents[1] / "examples"
TODAY = datetime.date(2027, 1, 1)


def test_fingerprint_survives_a_line_move_but_not_a_new_problem():
    a = Finding("a.tf", 3, "medium", "checkov", "Bucket not encrypted", rule="CKV_AWS_19")
    assert a.fingerprint == Finding("a.tf", 40, "medium", "checkov", "Bucket not encrypted",
                                    rule="CKV_AWS_19").fingerprint
    assert a.fingerprint != Finding("b.tf", 3, "medium", "checkov", "Bucket not encrypted",
                                    rule="CKV_AWS_19").fingerprint
    assert len(a.fingerprint) == 16


def test_ai_cannot_raise_a_critical(tmp_path):
    from infra_reviewer import ai
    answer = json.dumps({"findings": [
        {"line": 1, "evidence": "a = 1", "severity": "critical", "problem": "p"}]})
    assert ai.parse_findings(answer, "x.tf", "a = 1") == ([], 1)


# Suppressions

def write(root: Path, name: str, text: str) -> None:
    path = root / ".infra-reviewer" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def entry(**changes):
    item = {"rule": "CKV_AWS_18", "reason": "sandbox", "owner": "platform",
            "expires": datetime.date(2027, 6, 30)}
    return item | changes


def test_suppression_by_rule_and_path_and_its_expiry():
    sandbox = Finding("envs/sandbox/s3.tf", 1, "medium", "checkov", "No logging", rule="CKV_AWS_18")
    prod = Finding("envs/prod/s3.tf", 1, "medium", "checkov", "No logging", rule="CKV_AWS_18")
    review = Review(findings=[sandbox, prod])
    apply_suppressions(review, [entry(path="envs/sandbox/*")], TODAY)
    assert review.findings == [prod]
    assert [f for f, _ in review.suppressed] == [sandbox]

    review = Review(findings=[sandbox])
    apply_suppressions(review, [entry(expires=datetime.date(2026, 12, 31))], TODAY)
    assert review.findings == [sandbox]
    assert "until 2026-12-31" in review.expired[0]


def test_critical_findings_need_their_exact_fingerprint():
    secret = Finding("app.env", 2, "critical", "gitleaks", "Secret", rule="aws-access-token")
    review = Review(findings=[secret])
    apply_suppressions(review, [entry(rule="aws-access-token")], TODAY)
    assert review.findings == [secret]
    apply_suppressions(review, [entry(rule=None, fingerprint=secret.fingerprint)], TODAY)
    assert review.findings == []


@pytest.mark.parametrize("text, message", [
    ("- rule: X\n  owner: a\n  expires: 2027-01-01\n", "reason is required"),
    ("- reason: r\n  owner: a\n  expires: 2027-01-01\n", "needs a fingerprint or a rule"),
    ("- rule: X\n  reason: r\n  owner: a\n  expires: soon\n", "expires must be a date"),
    ("- rule: X\n  reason: r\n  owner: a\n  expires: 2027-01-01\n  until: x\n", "unknown key"),
    ("rule: X\n", "must be a list"),
])
def test_bad_suppression_file_is_refused(tmp_path, text, message):
    write(tmp_path, "suppressions.yaml", text)
    with pytest.raises(ValueError, match=message):
        load_suppressions(tmp_path)


def test_bad_settings_stop_the_review_before_anything_runs(tmp_path, monkeypatch):
    (tmp_path / "main.tf").write_text("a = 1\n")
    write(tmp_path, "suppressions.yaml", "- rule: X\n")
    monkeypatch.setattr(cli, "run_tools", lambda *a: pytest.fail("ran"))
    assert cli.main(["review", str(tmp_path)]) == 2


# Outputs

def sample_review():
    bad = Finding("a.tf", 4, "high", "checkov", "Open to the world", rule="CKV_AWS_24")
    gone = Finding("plan.json", 1, "critical", "plan", "Destroys aws_db_instance.main",
                   rule="destroy", resource="aws_db_instance.main", environment="prod")
    ok = Finding("b.tf", 2, "low", "checkov", "Minor", rule="CKV_AWS_1")
    review = Review(files={Path("a.tf"): "terraform"}, findings=[bad, gone],
                    plans=["plan.json (prod): 0 to add, 0 to change, 1 to destroy, 0 to replace"])
    review.suppressed.append((ok, entry(expires=datetime.date(2027, 6, 30))))
    return review, [bad, gone]


def test_sarif_has_levels_fingerprints_and_suppressions():
    review, _ = sample_review()
    sarif = json.loads(to_sarif(review, "0.2.0"))
    assert sarif["version"] == "2.1.0"
    results = sarif["runs"][0]["results"]
    assert [r["level"] for r in results] == ["error", "error", "note"]
    assert results[1]["ruleId"] == "plan/destroy"
    assert results[1]["properties"]["resource"] == "aws_db_instance.main"
    assert results[0]["partialFingerprints"]["infraReviewer/v1"] == review.findings[0].fingerprint
    assert results[2]["suppressions"][0]["kind"] == "external"
    assert {r["id"] for r in sarif["runs"][0]["tool"]["driver"]["rules"]} == {
        "checkov/CKV_AWS_24", "plan/destroy", "checkov/CKV_AWS_1"}


def test_json_report_has_the_decision_and_blocking_flags():
    review, blocking = sample_review()
    data = json.loads(to_json(review, blocking, 1))
    assert data["decision"] == "blocked"
    assert all(f["blocking"] for f in data["findings"])
    assert data["suppressed"][0]["suppression"]["owner"] == "platform"


def test_markdown_shows_plan_resources_and_accepted_findings():
    review, blocking = sample_review()
    text = to_markdown(review, blocking, [])
    assert "## Terraform plan" in text
    assert "`aws_db_instance.main` [plan]" in text
    assert "## Accepted (suppressed)" in text
    assert "Environments with findings: prod (1)" in text


def test_cli_writes_json_and_sarif(tmp_path, monkeypatch):
    (tmp_path / "main.tf").write_text("a = 1\n")
    found = Finding("main.tf", 1, "high", "checkov", "Bad", rule="CKV_X")
    monkeypatch.setattr(cli, "run_tools", lambda review, root: review.findings.append(found))
    out = tmp_path / "out"
    out.mkdir()
    code = cli.main(["review", str(tmp_path), "--json", str(out / "r.json"), "--sarif", str(out / "r.sarif")])
    assert code == 1
    assert json.loads((out / "r.json").read_text())["decision"] == "blocked"
    assert json.loads((out / "r.sarif").read_text())["runs"][0]["results"][0]["ruleId"] == "checkov/CKV_X"


# gitleaks

def test_gitleaks_findings_are_critical_and_never_show_the_secret(tmp_path, monkeypatch):
    (tmp_path / "app.env").write_text("x\nAWS_KEY=AKIAABCDEFGHIJKLMNOP\n")

    def fake(command, root, ok=(0, 1)):
        report = Path(command[command.index("--report-path") + 1])
        report.write_text(json.dumps([{"RuleID": "aws-access-token", "Description": "AWS key",
                                       "StartLine": 2, "Secret": "REDACTED", "File": command[-1]}]))

    monkeypatch.setattr(tools, "_run", fake)
    [finding] = tools.gitleaks({tmp_path / "app.env": "other"}, tmp_path)
    assert (finding.file, finding.line, finding.severity, finding.rule) == (
        "app.env", 2, "critical", "aws-access-token")
    assert "AKIA" not in finding.problem + finding.evidence


def test_gitleaks_also_scans_files_of_no_known_kind(tmp_path, monkeypatch):
    (tmp_path / "app.env").write_text("A=1\n")
    seen = []
    monkeypatch.setattr(tools, "_command", lambda name: [name])
    monkeypatch.setattr(tools, "TOOLS", {"gitleaks": (lambda files, root: seen.extend(files) or [], tools.ALL)})
    assert cli.main(["review", str(tmp_path)]) == 0
    assert [p.name for p in seen] == ["app.env"]


# Terraform plans

def change(address, actions, kind=None, replace_paths=None, mode="managed"):
    item = {"address": address, "mode": mode, "type": kind or address.split(".")[0],
            "change": {"actions": actions}}
    if replace_paths:
        item["change"]["replace_paths"] = replace_paths
    return item


def plan(*changes):
    return {"format_version": "1.2", "resource_changes": list(changes)}


def test_plan_flags_destroy_and_replace_by_how_much_they_can_lose():
    data = plan(
        change("aws_db_instance.main", ["delete"]),
        change("aws_instance.web", ["delete", "create"], replace_paths=[["ami"], ["tags", "Name"]]),
        change("aws_s3_bucket.logs", ["create", "delete"]),
        change("aws_iam_role.app", ["update"]),
        change("aws_vpc.new", ["create"]),
        change("data.aws_ami.ubuntu", ["read"], mode="data"),
        change("aws_subnet.a", ["no-op"]),
    )
    findings, summary = review_plan(data, "plan.json", "prod")
    by = {f.resource: f for f in findings}
    assert by["aws_db_instance.main"].severity == "critical"
    assert by["aws_db_instance.main"].rule == "destroy"
    assert by["aws_instance.web"].severity == "high"
    assert "forced by a change to ami, tags.Name" in by["aws_instance.web"].problem
    assert by["aws_s3_bucket.logs"].severity == "critical"
    assert set(by) == {"aws_db_instance.main", "aws_instance.web", "aws_s3_bucket.logs"}
    assert summary == "plan.json (prod): 1 to add, 1 to change, 1 to destroy, 2 to replace"
    assert all(f.environment == "prod" for f in findings)


def test_plan_change_limit_and_team_stateful_types():
    data = plan(*(change(f"null_resource.n{i}", ["create"]) for i in range(3)),
                change("custom_vault.main", ["delete"]))
    findings, _ = review_plan(data, "p.json", "prod", max_changes=3, extra_stateful=[r"custom_vault"])
    assert {f.rule: f.severity for f in findings} == {"destroy": "critical", "max-changes": "high"}


@pytest.mark.parametrize("text, message", [
    ("not json", "not a plan in JSON form"),
    ('{"resource_changes": []}', "not the output of"),
    ('{"format_version": "1.2", "errored": true}', "the plan failed"),
    ('{"format_version": "1.0", "values": {"root_module": {}}}', "not a plan"),
])
def test_bad_plan_is_refused(tmp_path, text, message):
    (tmp_path / "p.json").write_text(text)
    with pytest.raises(ValueError, match=message):
        read_plan(tmp_path / "p.json")


def test_example_plan_blocks_in_the_cli(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "run_tools", lambda review, root: None)
    assert cli.main(["review", str(tmp_path), "--plan", str(EXAMPLES / "plan.json")]) == 1
    out = capsys.readouterr().out
    assert "aws_db_instance.orders" in out
    assert "1 to destroy" in out


# Environments and gate settings

def test_environment_gate_is_stricter_where_the_config_says(tmp_path, monkeypatch):
    for env in ("prod", "dev"):
        (tmp_path / env).mkdir()
        (tmp_path / env / "main.tf").write_text("a = 1\n")
    write(tmp_path, "config.yaml", """
environments:
  prod: ["prod/*"]
  dev: ["dev/*"]
gate:
  prod: {fail_on: low}
""")

    def lows(review, root):
        review.findings += [Finding(f"{env}/main.tf", 1, "low", "checkov", "Minor", rule="R")
                            for env in ("prod", "dev")]

    monkeypatch.setattr(cli, "run_tools", lows)
    out = tmp_path / "r.json"
    assert cli.main(["review", str(tmp_path), "--json", str(out)]) == 1
    data = json.loads(out.read_text())
    assert {f["environment"]: f["blocking"] for f in data["findings"]} == {"prod": True, "dev": False}


@pytest.mark.parametrize("text, message", [
    ("colour: red\n", "unknown setting"),
    ("environments: {prod: prod/*}\n", "list of path globs"),
    ("environments: {prod: [a]}\ngate: {staging: {fail_on: low}}\n", "names no environment"),
    ("environments: {prod: [a]}\ngate: {prod: {fail_on: always}}\n", "must be one of"),
    ("environments: {prod: [a]}\ngate: {prod: {max_changes: -1}}\n", "whole number"),
    ("environments: {prod: [a]}\ngate: {prod: {approvers: 2}}\n", "may only set"),
    ("stateful_types: ['(']\n", "stateful_types"),
    ("environments: {prod: [a]}\ngate: {prod: {max_changes: true}}\n", "whole number"),
])
def test_bad_config_is_refused(tmp_path, text, message):
    write(tmp_path, "config.yaml", text)
    with pytest.raises(ValueError, match=message):
        load_config(tmp_path)


def test_environment_flag_applies_to_everything(tmp_path, monkeypatch):
    (tmp_path / "main.tf").write_text("a = 1\n")
    monkeypatch.setattr(cli, "run_tools", lambda review, root: review.findings.append(
        Finding("main.tf", 1, "low", "checkov", "Minor", rule="R")))
    out = tmp_path / "r.json"
    cli.main(["review", str(tmp_path), "--environment", "prod", "--json", str(out)])
    assert json.loads(out.read_text())["findings"][0]["environment"] == "prod"


# Fixes from the QA review

def test_two_secrets_in_one_file_get_two_fingerprints(tmp_path, monkeypatch):
    (tmp_path / "app.env").write_text("A=1\nKEY_ONE=x\nB=2\nKEY_TWO=y\n")
    monkeypatch.setattr(cli, "run_tools", lambda review, root: review.findings.extend(
        Finding("app.env", n, "critical", "gitleaks", "Secret in the code: key (k)", rule="k") for n in (2, 4)))
    out = tmp_path / "r.json"
    cli.main(["review", str(tmp_path), "--json", str(out)])
    prints = [f["fingerprint"] for f in json.loads(out.read_text())["findings"]]
    assert len(set(prints)) == 2
    # accepting the first secret does not accept the second one
    write(tmp_path, "suppressions.yaml",
          f"- fingerprint: '{prints[0]}'\n  reason: test key\n  owner: a\n  expires: 2999-01-01\n")
    cli.main(["review", str(tmp_path), "--json", str(out)])
    assert [f["line"] for f in json.loads(out.read_text())["findings"]] == [4]


def test_the_line_hash_follows_a_moved_line(tmp_path):
    (tmp_path / "a.tf").write_text("x\nresource \"a\" \"b\" {\n")
    first = cli._anchor(Finding("a.tf", 2, "medium", "checkov", "Bad", rule="R"), tmp_path)
    (tmp_path / "a.tf").write_text("x\ny\nz\nresource \"a\" \"b\" {\n")
    moved = cli._anchor(Finding("a.tf", 4, "medium", "checkov", "Bad", rule="R"), tmp_path)
    assert first.anchor and first.fingerprint == moved.fingerprint


@pytest.mark.parametrize("flags, config, blocked", [
    ([], "gate: {prod: {fail_on: never}}", True),  # a config cannot loosen the gate
    (["--fail-on", "never"], "", True),  # a critical always blocks
])
def test_critical_always_blocks(tmp_path, monkeypatch, flags, config, blocked):
    (tmp_path / "prod").mkdir()
    (tmp_path / "prod/main.tf").write_text("a = 1\n")
    write(tmp_path, "config.yaml", "environments: {prod: ['prod/*']}\n" + config)
    monkeypatch.setattr(cli, "run_tools", lambda review, root: review.findings.append(
        Finding("prod/main.tf", 1, "critical", "gitleaks", "Secret", rule="k")))
    assert (cli.main(["review", str(tmp_path), *flags]) == 1) is blocked


def test_environment_settings_only_tighten():
    from infra_reviewer.config import Config
    config = Config({"prod": ["*"]}, {"prod": {"fail_on": "high", "ai_fail_on": "low"}})
    medium = Finding("a.tf", 1, "medium", "checkov", "x", environment="prod")
    assert cli.blocks(medium, "medium", "high", config)  # high in config is looser: flag wins
    assert cli.blocks(Finding("a.tf", 1, "low", "ai", "x", "e", environment="prod"), "medium", "high", config)


def test_unknown_environment_flag_is_refused(tmp_path):
    write(tmp_path, "config.yaml", "environments: {prod: ['prod/*']}\n")
    assert cli.main(["review", str(tmp_path), "--environment", "prd"]) == 2


def test_a_plan_given_as_a_relative_path_is_not_scanned_as_a_file(tmp_path, monkeypatch):
    (tmp_path / "plan.json").write_text((EXAMPLES / "plan.json").read_text())
    seen = []
    monkeypatch.setattr(cli, "run_tools", lambda review, root: seen.extend(review.others))
    monkeypatch.chdir(tmp_path)
    cli.main(["review", ".", "--plan", "plan.json"])
    assert seen == []


def test_sarif_paths_start_at_the_repository_root(tmp_path, monkeypatch):
    import subprocess
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    folder = tmp_path / "infra"
    folder.mkdir()
    (folder / "main.tf").write_text("a = 1\n")
    monkeypatch.setattr(cli, "run_tools", lambda review, root: review.findings.append(
        Finding("main.tf", 1, "high", "checkov", "Bad", rule="R")))
    out = tmp_path / "r.sarif"
    cli.main(["review", str(folder), "--sarif", str(out)])
    location = json.loads(out.read_text())["runs"][0]["results"][0]["locations"][0]
    assert location["physicalLocation"]["artifactLocation"]["uri"] == "infra/main.tf"


@pytest.mark.parametrize("name", ["config.yaml", "suppressions.yaml", "prompts/_context.md"])
def test_linked_settings_are_refused(tmp_path, name):
    from infra_reviewer import ai
    secret = tmp_path / "outside.txt"
    secret.write_text("TOKEN=abc")
    (tmp_path / "repo/.infra-reviewer/prompts").mkdir(parents=True)
    (tmp_path / "repo/.infra-reviewer" / name).symlink_to(secret)
    root = tmp_path / "repo"
    with pytest.raises(ValueError, match="links are not allowed"):
        load_config(root)
        load_suppressions(root)
        ai.build_system_prompt("terraform", root)


def test_linters_get_only_safe_variables(tmp_path, monkeypatch):
    import sys
    for name in ("ARM_CLIENT_SECRET", "GOOGLE_CREDENTIALS", "TF_TOKEN_app_terraform_io", "VAULT_TOKEN"):
        monkeypatch.setenv(name, "canary")
    show = [sys.executable, "-c", "import os; print(dict(os.environ))"]
    done = tools._run(show, tmp_path)
    assert "canary" not in done.stdout
    assert "PATH" in done.stdout


def test_gitleaks_ignores_repo_ignore_files_and_flags_inline_allows(tmp_path, monkeypatch):
    (tmp_path / "app.env").write_text("A=1\nKEY=x # gitleaks:allow\n")
    commands = []
    monkeypatch.setattr(tools, "_run", lambda command, root, ok=(0, 1): commands.append(command))
    [finding] = tools.gitleaks({tmp_path / "app.env": "other"}, tmp_path)
    assert (finding.line, finding.rule, finding.severity) == (2, "inline-allow", "high")
    ignore = commands[0][commands[0].index("--gitleaks-ignore-path") + 1]
    assert not Path(ignore).is_relative_to(tmp_path)


def test_bad_fingerprint_is_refused(tmp_path):
    write(tmp_path, "suppressions.yaml",
          "- fingerprint: 1234\n  reason: r\n  owner: a\n  expires: 2999-01-01\n")
    with pytest.raises(ValueError, match="16 hex characters"):
        load_suppressions(tmp_path)
