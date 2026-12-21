"""Policy as code (Conftest) and Kubernetes deprecations (Pluto), with fake tool output."""
import json
from importlib import resources
from pathlib import Path
from types import SimpleNamespace

import pytest

from infra_reviewer import tools
from infra_reviewer.config import load_config


def fake_run(monkeypatch, outputs, calls=None):
    """Each call to a tool gets the next output; the command is recorded."""
    replies = iter(outputs)

    def run(command, root, ok=(0, 1)):
        if calls is not None:
            calls.append(command)
        return SimpleNamespace(stdout=next(replies), stderr="", returncode=0)
    monkeypatch.setattr(tools, "_run", run)


def write_config(root: Path, text: str):
    (root / ".infra-reviewer").mkdir(exist_ok=True)
    (root / ".infra-reviewer/config.yaml").write_text(text)


def test_policy_pack_ships_with_the_package():
    folder = resources.files("infra_reviewer") / "policies"
    names = {p.name for p in folder.iterdir()}
    assert {"kubernetes.rego", "terraform.rego"} <= names
    for name in names:
        text = (folder / name).read_text(encoding="utf-8")
        assert "import rego.v1" in text
        assert "package infra_reviewer." in text


def test_conftest_failures_block_and_warnings_do_not(tmp_path, monkeypatch):
    output = json.dumps([
        {"filename": str(tmp_path / "d.yaml"), "namespace": "infra_reviewer.kubernetes", "successes": 2,
         "failures": [{"msg": "IR_K8S_003: Deployment web: container web runs privileged"}],
         "warnings": [{"msg": "IR_K8S_001: Deployment web: container web uses image \"nginx\""}]},
        {"filename": str(tmp_path / "d.yaml"), "namespace": "team", "successes": 0,
         "failures": [{"msg": "Every Deployment needs an owner label"}]},
    ])
    calls = []
    fake_run(monkeypatch, [output], calls)
    found = tools.conftest({tmp_path / "d.yaml": "kubernetes"}, tmp_path)
    assert [(f.file, f.line, f.severity, f.rule) for f in found] == [
        ("d.yaml", 1, "high", "IR_K8S_003"),
        ("d.yaml", 1, "medium", "IR_K8S_001"),
        ("d.yaml", 1, "high", "policy"),
    ]
    assert found[0].problem == "Deployment web: container web runs privileged (IR_K8S_003)"
    assert found[2].problem == "Every Deployment needs an owner label"
    command = calls[0]
    assert command[command.index("--parser") + 1] == "yaml"
    assert command.count("--policy") == 1  # no team folder
    assert "--all-namespaces" in command and "--config-file" in command


def test_conftest_runs_team_policies_and_one_parser_per_kind(tmp_path, monkeypatch):
    (tmp_path / ".infra-reviewer/policies").mkdir(parents=True)
    calls = []
    fake_run(monkeypatch, ["[]"] * 4, calls)
    files = {tmp_path / "main.tf": "terraform", tmp_path / "d.yaml": "kubernetes"}
    assert tools.conftest(files, tmp_path) == []
    # built-in and team policies run apart, so a team rule cannot switch off a built-in one
    assert [c[c.index("--parser") + 1] for c in calls] == ["yaml", "yaml", "hcl2", "hcl2"]
    assert all(c.count("--policy") == 1 for c in calls)
    assert str(tmp_path / ".infra-reviewer/policies") in calls[1]
    assert str(tmp_path / ".infra-reviewer/policies") not in calls[0]
    assert str(tmp_path / "main.tf") in calls[2] and str(tmp_path / "d.yaml") not in calls[2]


def test_linked_team_policies_are_refused(tmp_path, monkeypatch):
    (tmp_path / ".infra-reviewer/policies").mkdir(parents=True)
    (tmp_path / ".infra-reviewer/policies/x.rego").symlink_to("/etc/hostname")
    fake_run(monkeypatch, ["[]"] * 2)
    with pytest.raises(tools.ToolError, match="links are not allowed"):
        tools.conftest({tmp_path / "d.yaml": "kubernetes"}, tmp_path)


def test_conftest_without_json_is_an_error(tmp_path, monkeypatch):
    fake_run(monkeypatch, ["Error: running test: parse configurations"])
    with pytest.raises(tools.ToolError):
        tools.conftest({tmp_path / "d.yaml": "kubernetes"}, tmp_path)


PLUTO = json.dumps({"items": [
    {"name": "old", "filePath": "x", "deprecated": True, "removed": True, "replacementAvailable": True,
     "api": {"version": "extensions/v1beta1", "kind": "Deployment", "deprecated-in": "v1.9.0",
             "removed-in": "v1.16.0", "replacement-api": "apps/v1", "component": "k8s"}},
    {"name": "hpa", "filePath": "x", "deprecated": True, "removed": False, "replacementAvailable": False,
     "api": {"version": "autoscaling/v2beta2", "kind": "HorizontalPodAutoscaler", "deprecated-in": "v1.23.0",
             "removed-in": "v1.26.0", "replacement-api": "autoscaling/v2", "component": "k8s"}},
    {"name": "later", "filePath": "x", "deprecated": False, "removed": False,
     "api": {"version": "a/v1beta1", "kind": "Thing", "deprecated-in": "v9.0.0", "removed-in": ""}},
], "target-versions": {"k8s": "v1.25.0"}})


def test_pluto_removed_is_high_and_deprecated_is_medium(tmp_path, monkeypatch):
    calls = []
    fake_run(monkeypatch, [PLUTO], calls)
    found = tools.pluto({tmp_path / "d.yaml": "kubernetes"}, tmp_path)
    assert [(f.file, f.severity, f.rule) for f in found] == [
        ("d.yaml", "high", "extensions/v1beta1"),
        ("d.yaml", "medium", "autoscaling/v2beta2"),
    ]
    assert found[0].problem == "Deployment old: extensions/v1beta1 is removed in v1.16.0"
    assert found[0].fix == "Use apps/v1"
    assert "--target-versions" not in calls[0]


def test_pluto_uses_the_target_version_from_config(tmp_path, monkeypatch):
    write_config(tmp_path, 'kubernetes:\n  target_version: "1.33"\n')
    calls = []
    fake_run(monkeypatch, ['{"target-versions": {"k8s": "v1.33"}}'], calls)
    assert tools.pluto({tmp_path / "d.yaml": "kubernetes"}, tmp_path) == []
    assert calls[0][-2:] == ["--target-versions", "k8s=v1.33"]


def test_pluto_renders_charts_and_reports_on_chart_yaml(tmp_path, monkeypatch):
    chart = tmp_path / "chart"
    (chart / "templates").mkdir(parents=True)
    (chart / "Chart.yaml").write_text("apiVersion: v2\nname: web\nversion: 1.0.0\n")
    write_config(tmp_path, 'kubernetes:\n  target_version: "v1.30.2"\n')
    monkeypatch.setattr(tools.shutil, "which", lambda name: name)
    calls = []
    fake_run(monkeypatch, ["kind: Deployment\n", PLUTO], calls)
    found = tools.pluto({chart / "templates/x.yaml": "helm", chart / "values.yaml": "helm"}, tmp_path)
    assert {f.file for f in found} == {"chart/Chart.yaml"}
    assert calls[0] == ["helm", "template", str(chart), "--kube-version", "v1.30.2"]
    assert calls[1][:2] == ["pluto", "detect"]


def test_a_chart_that_does_not_render_blocks(tmp_path, monkeypatch):
    (tmp_path / "Chart.yaml").write_text("name: web\n")
    monkeypatch.setattr(tools.shutil, "which", lambda name: name)
    monkeypatch.setattr(tools, "_run", lambda command, root, ok=(0, 1): SimpleNamespace(
        stdout="", stderr="Error: found in Chart.yaml, but missing in charts/ directory: db", returncode=1))
    [found] = tools.pluto({tmp_path / "values.yaml": "helm"}, tmp_path)
    assert (found.file, found.severity) == ("Chart.yaml", "medium")
    assert "missing in charts/" in found.problem


def test_pluto_without_helm_is_an_error_for_charts(tmp_path, monkeypatch):
    (tmp_path / "Chart.yaml").write_text("name: web\n")
    monkeypatch.setattr(tools.shutil, "which", lambda name: None)
    with pytest.raises(tools.ToolError, match="helm"):
        tools.pluto({tmp_path / "values.yaml": "helm"}, tmp_path)


def test_pluto_output_without_items_field_shape_is_an_error(tmp_path, monkeypatch):
    fake_run(monkeypatch, ['{"items": [{"name": "x"}]}'])
    with pytest.raises(KeyError):  # run_tools turns this into a visible error
        tools.pluto({tmp_path / "d.yaml": "kubernetes"}, tmp_path)


@pytest.mark.parametrize("text, version", [
    ('kubernetes:\n  target_version: "1.33"\n', "v1.33"),
    ('kubernetes:\n  target_version: "v1.30.2"\n', "v1.30.2"),
    ("kubernetes: {}\n", ""),
    ("gate: {}\n", ""),
])
def test_kubernetes_target_version_is_read(tmp_path, text, version):
    write_config(tmp_path, text)
    assert load_config(tmp_path).kubernetes_version == version


@pytest.mark.parametrize("text", [
    "kubernetes:\n  target_version: 1.30\n",  # YAML reads 1.30 as the number 1.3
    'kubernetes:\n  target_version: "latest"\n',
    'kubernetes:\n  target_version: "1.33"\n  context: prod\n',
    "kubernetes: [1.33]\n",
])
def test_bad_kubernetes_settings_are_refused(tmp_path, text):
    write_config(tmp_path, text)
    with pytest.raises(ValueError, match="kubernetes"):
        load_config(tmp_path)


def test_policy_and_deprecation_checks_are_registered():
    assert tools.TOOLS["conftest"][1] == {"kubernetes", "terraform"}
    assert tools.TOOLS["pluto"][1] == {"kubernetes", "helm"}
