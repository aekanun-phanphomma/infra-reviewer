"""Run real linters and turn their output into findings."""
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from importlib import resources
from pathlib import Path

from .config import load_config, own_path
from .models import Finding, Review

TIMEOUT = 600
# Linters read config files from the reviewed repository, and some print variables they
# expand (docker compose). So they get only these variables, never the job's secrets.
SAFE_ENV = {"PATH", "HOME", "USER", "LANG", "TMPDIR", "TMP", "TEMP", "SYSTEMROOT",
            "DOCKER_HOST", "DOCKER_CONFIG", "DOCKER_CERT_PATH", "DOCKER_TLS_VERIFY",
            "SSL_CERT_FILE", "SSL_CERT_DIR", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY"}
SAFE_PREFIXES = ("LC_", "XDG_")
CHECKOV_FRAMEWORKS = {
    "terraform": "terraform",
    "dockerfile": "dockerfile",
    "kubernetes": "kubernetes",
    "github-actions": "github_actions",
    "azure-pipelines": "azure_pipelines",
    "ansible": "ansible",
}


TEAM_POLICIES = Path(".infra-reviewer/policies")
POLICY_PARSERS = {"kubernetes": "yaml", "terraform": "hcl2"}
RULE_ID = re.compile(r"([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+):\s*(.+)", re.DOTALL)  # "IR_K8S_001: text"


class ToolError(Exception):
    pass


def _run(command: list[str], root: Path, ok: tuple[int, ...] = (0, 1)):
    env = {k: v for k, v in os.environ.items()
           if k.upper() in SAFE_ENV or k.upper().startswith(SAFE_PREFIXES)}
    try:
        done = subprocess.run(
            command, cwd=root, env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=TIMEOUT,
        )
    except subprocess.TimeoutExpired as error:
        raise ToolError(f"timed out after {TIMEOUT}s") from error
    if done.returncode not in ok:
        raise ToolError(f"exit {done.returncode}: {(done.stderr or done.stdout).strip()[-400:]}")
    return done


def _json(done) -> object:
    try:
        return json.loads(done.stdout)
    except json.JSONDecodeError as error:
        raise ToolError(f"no JSON output: {(done.stderr or done.stdout).strip()[-400:]}") from error


def _rel(path: str, root: Path) -> str:
    full = Path(path) if Path(path).is_absolute() else root / path
    try:
        return full.resolve().relative_to(root).as_posix()
    except ValueError:
        return Path(path).as_posix()


def checkov(files: dict[Path, str], root: Path) -> list[Finding]:
    frameworks = sorted({CHECKOV_FRAMEWORKS[k] for k in files.values() if k in CHECKOV_FRAMEWORKS})
    data = _json(_run(
        [*_command("checkov"), "-f", *map(str, files), "--framework", *frameworks, "secrets",
         "-o", "json", "--quiet", "--compact", "--skip-download"], root))
    findings = []
    for report in data if isinstance(data, list) else [data]:
        if report.get("summary", {}).get("parsing_errors"):
            raise ToolError(f"could not parse every {report.get('check_type')} file")
        for check in report.get("results", {}).get("failed_checks", []):
            findings.append(Finding(
                file=_rel(check["file_abs_path"], root),
                line=max(1, check["file_line_range"][0]),
                # Open-source Checkov reports no severity. Its secret checks match gitleaks.
                severity="critical" if check["check_id"].startswith("CKV_SECRET") else "medium",
                source="checkov",
                problem=f"{check['check_name']} ({check['check_id']})",
                rule=check["check_id"],
                resource=str(check.get("resource") or "") if report.get("check_type") == "terraform" else "",
            ))
    return findings


def ansible_lint(files: dict[Path, str], root: Path) -> list[Finding]:
    levels = {"blocker": "high", "critical": "high", "major": "medium"}
    data = _json(_run(
        ["ansible-lint", "--offline", "--nocolor", "-f", "json", *map(str, files)], root, (0, 2)))
    findings = []
    for item in data:
        where = item["location"]
        begin = where["lines"]["begin"] if "lines" in where else where["positions"]["begin"]
        findings.append(Finding(
            _rel(where["path"], root), begin["line"] if isinstance(begin, dict) else begin,
            levels.get(item.get("severity"), "low"), "ansible-lint",
            f"{item['description']} ({item['check_name']})", rule=item["check_name"]))
    return findings


def actionlint(files: dict[Path, str], root: Path) -> list[Finding]:
    data = _json(_run(["actionlint", "-format", "{{json .}}", *map(str, files)], root))
    return [
        Finding(_rel(i["filepath"], root), i["line"], "high", "actionlint",
                f"{i['message']} ({i['kind']})", rule=i["kind"])
        for i in data or []
    ]


def hadolint(files: dict[Path, str], root: Path) -> list[Finding]:
    levels = {"error": "high", "warning": "medium"}
    data = _json(_run(["hadolint", "-f", "json", *map(str, files)], root))
    return [
        Finding(_rel(i["file"], root), i["line"], levels.get(i["level"], "low"), "hadolint",
                f"{i['message']} ({i['code']})", rule=i["code"])
        for i in data
    ]


def kubeconform(files: dict[Path, str], root: Path) -> list[Finding]:
    data = _json(_run(
        ["kubeconform", "-output", "json", "-ignore-missing-schemas", *map(str, files)], root))
    return [
        Finding(_rel(i["filename"], root), 1, "high", "kubeconform",
                f"{i.get('kind') or 'File'} {i.get('name', '')}: {i['msg']}")
        for i in data.get("resources") or []
        if i["status"] in {"statusInvalid", "statusError"}
    ]


def _one_by_one(tool: str, args: list[str]) -> Callable:
    """For validators that only say yes or no about a single file."""
    def run(files: dict[Path, str], root: Path) -> list[Finding]:
        findings = []
        for file in files:
            command = [tool, *(str(file) if a == "FILE" else a for a in args)]
            done = _run(command, root, tuple(range(256)))
            if done.returncode:
                message = " ".join((done.stderr + done.stdout).split())[-400:]
                findings.append(Finding(_rel(str(file), root), 1, "high", tool, message))
        return findings
    return run


docker = _one_by_one("docker", ["compose", "-f", "FILE", "config", "--quiet"])
promtool = _one_by_one("promtool", ["check", "rules", "FILE"])


def helm(files: dict[Path, str], root: Path) -> list[Finding]:
    charts = {_chart(f) for f in files}
    findings = []
    for chart in sorted(charts):
        done = _run(["helm", "lint", str(chart)], root)
        found = re.findall(r"^\[(ERROR|WARNING)\] (.+)$", done.stdout + done.stderr, re.MULTILINE)
        if done.returncode and not found:
            raise ToolError((done.stderr or done.stdout).strip()[-400:])
        findings += [
            Finding(_rel(str(chart / "Chart.yaml"), root), 1,
                    "high" if level == "ERROR" else "low", "helm", message.strip())
            for level, message in found
        ]
    return findings


def gitleaks(files: dict[Path, str], root: Path) -> list[Finding]:
    """A committed secret always blocks. The secret itself never reaches the report."""
    findings = []
    with tempfile.TemporaryDirectory() as folder:
        report = Path(folder) / "gitleaks.json"
        # An empty folder, so a .gitleaksignore in the reviewed repository cannot hide a secret
        ignore = Path(folder) / "ignore"
        ignore.mkdir()
        for file in files:
            report.unlink(missing_ok=True)
            _run(["gitleaks", "dir", "--no-banner", "--no-color", "--redact", "--exit-code", "0",
                  "--gitleaks-ignore-path", str(ignore),
                  "--report-format", "json", "--report-path", str(report), str(file)], root, (0,))
            data = json.loads(report.read_text(encoding="utf-8") or "[]") if report.exists() else []
            findings += [
                Finding(_rel(str(file), root), max(1, i.get("StartLine") or 1), "critical", "gitleaks",
                        f"Secret in the code: {i.get('Description') or i['RuleID']} ({i['RuleID']})",
                        fix="Remove it, rotate the secret, and load it from a secret store",
                        rule=i["RuleID"])
                for i in data
            ]
            text = file.read_text(encoding="utf-8", errors="replace").split("\n")
            findings += [
                Finding(_rel(str(file), root), n, "high", "gitleaks",
                        "Secret scanning is turned off for this line (gitleaks:allow)",
                        fix="Remove the comment; accept a known false positive in "
                            ".infra-reviewer/suppressions.yaml instead", rule="inline-allow")
                for n, line in enumerate(text, 1) if "gitleaks:allow" in line
            ]
    return findings


def _chart(file: Path) -> Path:
    return next(d for d in file.parents if (d / "Chart.yaml").is_file())


def conftest(files: dict[Path, str], root: Path) -> list[Finding]:
    """The built-in Rego rules, plus the team's own from .infra-reviewer/policies/."""
    # Run apart, so a team rule (such as an `exception`) can never switch off a built-in one
    packs = [str(resources.files("infra_reviewer") / "policies")]
    try:
        team = own_path(root, TEAM_POLICIES)
    except ValueError as error:
        raise ToolError(str(error)) from error
    if team and team.is_dir():
        if any(p.is_symlink() for p in team.rglob("*")):
            raise ToolError(f"{TEAM_POLICIES}: links are not allowed here")
        packs.append(str(team))
    findings = []
    with tempfile.TemporaryDirectory() as folder:
        # An empty settings file, so a conftest.toml in the reviewed repo cannot skip files
        settings = Path(folder) / "conftest.toml"
        settings.write_text("")
        for kind, parser in POLICY_PARSERS.items():
            group = [str(f) for f, k in files.items() if k == kind]
            if not group:
                continue
            data = [result for pack in packs for result in _json(_run(
                ["conftest", "test", "--config-file", str(settings), "--policy", pack, "--all-namespaces",
                 "--parser", parser, "--no-color", "-o", "json", *group], root))]
            for result in data:
                for key, severity in (("failures", "high"), ("warnings", "medium")):
                    for item in result.get(key) or []:
                        found = RULE_ID.fullmatch(item["msg"].strip())
                        rule, text = found.groups() if found else ("policy", item["msg"])
                        findings.append(Finding(
                            _rel(result["filename"], root), 1, severity, "conftest",
                            f"{text} ({rule})" if found else text, rule=rule))
    return findings


def pluto(files: dict[Path, str], root: Path) -> list[Finding]:
    """Kubernetes APIs that are deprecated or removed in the target version. Charts are rendered first."""
    try:
        version = load_config(root).kubernetes_version
    except ValueError as error:
        raise ToolError(str(error)) from error
    target = ["--target-versions", f"k8s={version}"] if version else []
    findings = []
    for file, kind in files.items():
        if kind == "kubernetes":
            findings += _deprecations(file, file, target, root)
    charts = sorted({_chart(f) for f, k in files.items() if k == "helm"})
    if charts and not shutil.which("helm"):
        raise ToolError("helm is needed to render charts")
    with tempfile.TemporaryDirectory() as folder:
        rendered = Path(folder) / "rendered.yaml"
        for chart in charts:
            kube = ["--kube-version", version] if version else []
            done = _run(["helm", "template", str(chart), *kube], root, tuple(range(256)))
            if done.returncode:  # a broken chart blocks, it does not make the review incomplete
                message = " ".join((done.stderr or done.stdout).split())[-400:]
                findings.append(Finding(
                    _rel(str(chart / "Chart.yaml"), root), 1, "medium", "pluto",
                    f"Chart could not be rendered, so its Kubernetes APIs were not checked: {message}",
                    fix="Fix the chart, or run `helm dependency build` before the review"))
                continue
            rendered.write_text(done.stdout)
            findings += _deprecations(rendered, chart / "Chart.yaml", target, root)
    return findings


def _deprecations(path: Path, shown: Path, target: list[str], root: Path) -> list[Finding]:
    # exit 2, 3, 4: deprecated, removed, or no replacement yet
    data = _json(_run(["pluto", "detect", str(path), "-o", "json", *target], root, (0, 2, 3, 4)))
    findings = []
    for item in data.get("items") or []:
        api = item["api"]
        if not (item["removed"] or item["deprecated"]):
            continue
        when = f"removed in {api['removed-in']}" if item["removed"] else f"deprecated in {api['deprecated-in']}"
        findings.append(Finding(
            _rel(str(shown), root), 1, "high" if item["removed"] else "medium", "pluto",
            f"{api['kind']} {item['name']}: {api['version']} is {when}",
            fix=f"Use {api['replacement-api']}" if api.get("replacement-api") else "",
            rule=api["version"]))
    return findings


ALL = "all"  # every file found, even of no known kind
TOOLS: dict[str, tuple[Callable, set[str] | str | None]] = {
    "checkov": (checkov, None),  # None: every file, because it also looks for secrets
    "ansible-lint": (ansible_lint, {"ansible"}),
    "actionlint": (actionlint, {"github-actions"}),
    "hadolint": (hadolint, {"dockerfile"}),
    "kubeconform": (kubeconform, {"kubernetes"}),
    "docker": (docker, {"compose"}),
    "promtool": (promtool, {"prometheus"}),
    "helm": (helm, {"helm"}),
    "gitleaks": (gitleaks, ALL),
    "conftest": (conftest, set(POLICY_PARSERS)),
    "pluto": (pluto, {"kubernetes", "helm"}),
}


def _command(tool: str) -> list[str] | None:
    if tool == "checkov" and importlib.util.find_spec("checkov"):
        # -P: do not import Python files from the reviewed repository
        return [sys.executable, "-P", "-m", "checkov.main"]
    return [tool] if shutil.which(tool) else None


def run_tools(review: Review, root: Path) -> None:
    for name, (check, kinds) in TOOLS.items():
        if kinds == ALL:
            files = {**review.files, **{f: "other" for f in review.others}}
        else:
            files = {f: k for f, k in review.files.items()
                     if k != "broken-yaml" and (kinds is None or k in kinds)}
        if not files:
            continue
        if not _command(name):
            review.missing.append(f"{name} ({', '.join(sorted(set(files.values())))})")
            continue
        try:
            review.findings += check(files, root)
        except (ToolError, OSError, KeyError, TypeError, AttributeError, ValueError) as error:
            review.errors.append(f"{name}: {error}")
