"""Run the real linters on broken and correct files. Skipped locally if a tool is missing."""
import os
from pathlib import Path

import pytest

from infra_reviewer import tools
from infra_reviewer.classify import classify

EXAMPLES = Path(__file__).parents[1] / "examples"

BAD = {
    "ansible-lint": "playbook.yml",
    "actionlint": ".github/workflows/build.yml",
    "hadolint": "Dockerfile",
    "kubeconform": "deployment.yaml",
    "docker": "compose.yml",
    "promtool": "alerts.yml",
    "helm": "chart/Chart.yaml",
    "checkov": "main.tf",
}
GOOD = {
    "ansible-lint": ("playbook.yml", """---
- name: Configure web servers
  hosts: web
  become: true
  tasks:
    - name: Install nginx
      ansible.builtin.apt:
        name: nginx
        state: present
"""),
    "actionlint": (".github/workflows/ci.yml", """on: push
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - run: echo ok
"""),
    "hadolint": ("Dockerfile", 'FROM python:3.12-slim\nWORKDIR /srv\nCMD ["python", "app.py"]\n'),
    "kubeconform": ("cm.yaml", "apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: a\n"),
    "docker": ("compose.yml", "services:\n  web:\n    image: nginx:1.29\n"),
    "promtool": ("rules.yml", """groups:
  - name: a
    rules:
      - alert: Down
        expr: up == 0
"""),
    "helm": ("Chart.yaml", "apiVersion: v2\nname: web\nversion: 1.0.0\nicon: https://example.com/i.png\n"),
    "checkov": ("main.tf", 'variable "name" {\n  type = string\n}\n'),
}


def need(tool):
    if not tools._command(tool):
        if os.environ.get("REQUIRE_TOOLS"):
            pytest.fail(f"{tool} is not installed")
        pytest.skip(f"{tool} is not installed")


@pytest.mark.parametrize("tool", BAD)
def test_broken_file_is_found(tool):
    need(tool)
    file = EXAMPLES / BAD[tool]
    findings = tools.TOOLS[tool][0]({file: classify(file)}, EXAMPLES)
    assert findings
    assert {f.file for f in findings} == {BAD[tool]}
    assert any(f.severity in {"medium", "high"} for f in findings)


@pytest.mark.parametrize("tool", GOOD)
def test_correct_file_passes(tool, tmp_path):
    need(tool)
    name, text = GOOD[tool]
    file = tmp_path / name
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text, newline="\n")
    if tool == "helm":
        (tmp_path / "values.yaml").write_text("name: web\n")
        (tmp_path / "templates").mkdir()
    assert tools.TOOLS[tool][0]({file: classify(file)}, tmp_path.resolve()) == []


def test_gitleaks_finds_a_secret_and_passes_clean_text(tmp_path):
    need("gitleaks")
    # Built at run time, so no secret-looking text is committed to this repository
    key = "q8Zr3xV0" + "pL9mT2wK" + "7sB4nH6y" + "J1cF5dGe"
    leaky = tmp_path / "settings.env"
    leaky.write_text(f'name = "web"\napi_key = "{key}"\n')
    clean = tmp_path / "clean.env"
    clean.write_text('name = "web"\n')
    findings = tools.gitleaks({leaky: "other", clean: "other"}, tmp_path.resolve())
    assert [(f.file, f.line, f.severity) for f in findings] == [("settings.env", 2, "critical")]
    assert key not in findings[0].problem
