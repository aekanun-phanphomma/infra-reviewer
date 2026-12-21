# Infra Reviewer — notes for Claude

Merge gate for infrastructure code: real linters decide pass/fail, then an LLM adds
judgement calls. Ships as a CLI (`infra-reviewer`) and a composite GitHub Action (`action.yml`).
User-facing docs: `README.md`. Progress and next steps: `docs/STATUS.md`.
Target product design and phases: `docs/DESIGN.md` (read only the section the task needs).

## Start of session (keep it cheap)
1. Read `docs/STATUS.md` — what is done, what is next. Do not re-read the whole repo.
2. Open only the modules the task touches, using the map below.

## Code map (`src/infra_reviewer/`)
| File | Does |
|---|---|
| `cli.py` | argparse entry, `review` and `runbook` commands, exit codes 0/1/2, per-environment gate (`blocks`), `--plan`, `--json`, `--sarif`, `--environment` |
| `config.py` | `.infra-reviewer/config.yaml`: environments (path globs), gate per env, `stateful_types`, `kubernetes.target_version`; strict validation |
| `suppress.py` | `.infra-reviewer/suppressions.yaml`: reason + owner + expires required; critical only by fingerprint |
| `plan.py` | `terraform show -json` → destroy / replace findings (critical on stateful types), change counts, max_changes |
| `context.py` | diff-aware AI input: changed hunks ± 20 lines with real line numbers, related files (values.yaml, Services, variables/outputs.tf) |
| `classify.py` | find files (git, `--changed-since`) and decide each file's kind; no AI |
| `tools.py` | run real linters (checkov, hadolint, actionlint, ansible-lint, kubeconform, helm, promtool, compose, gitleaks, conftest, pluto) → `Finding` |
| `policies/*.rego` | built-in Conftest rules (Rego v1); ids like `IR_K8S_001` become `Finding.rule` |
| `ai.py` | `run_ai`: per file, reviewers (`REVIEWERS` = security, reliability, cost; + `standards` if `.infra-reviewer/knowledge/` has files) run in parallel → `merge` (one finding per line, no model) → verifier (`parse_verdict`: keep/drop/lower only). Also: redact secrets, drop findings without a real quoted line, cap AI at `high`, cache, token budget (`_Asker`) |
| `providers.py` | `connect()` → `Model` for openai / azure / aws (Bedrock); `ProviderError` |
| `report.py` | markdown report, JSON (`to_json`), SARIF 2.1.0 (`to_sarif`), token/cost summary |
| `comment.py` | post/update one PR comment (run by the Action, gets the GitHub token only) |
| `runbook.py` | draft a runbook from a Prometheus alert |
| `models.py` | `Finding` (with `rule`, `resource`, `environment`, `fingerprint`), `Review`; severities low → critical |
| `prompts/*.md` | system prompt = `_base` + `reviewers/<name>` + kind prompt (or knowledge for `standards`) + team `_context` + `_output` (not tunable). `_verify.md` = verifier. Team overrides in `.infra-reviewer/prompts/` |

Tests: `tests/` (`test_review.py` main, `test_gate.py` = suppressions/SARIF/JSON/plan/environments/gitleaks,
`test_context.py` = diff context, `test_orchestrator.py` = reviewers/merge/verifier/knowledge,
`test_providers.py`, `test_comment.py`,
`test_policy.py` = conftest/pluto parsers with fake output,
`test_real_tools.py` = runs real linters, skipped when not installed).
`tests/conftest.py` forces one `general` reviewer and no verifier; orchestrator tests opt back in.
Fixtures that must be blocked by CI: `examples/` (incl. `examples/plan.json`).

## Commands
```bash
pip install -e ".[dev]"
pytest -q                                   # linter tests skip if tools missing
bash scripts/install-tools.sh ~/.local/bin  # install all linters (CI does this)
REQUIRE_TOOLS=1 pytest                      # fail instead of skip, as CI does
infra-reviewer review examples              # linters only, offline
```

## Rules to keep
- Linters run without API keys or cloud env vars; never import Python from the reviewed repo
  (`PYTHONSAFEPATH=1` in the Action). Trigger is `pull_request`, never `pull_request_target`.
- An AI finding must quote a line that exists in the file, else it is dropped.
  An unreadable AI answer fails the review (exit 2), never passes it.
- Exit 2 (incomplete) is never treated as a pass. A wrong config, suppression file or plan is exit 2.
- Only deterministic checks may give `critical`; the AI is capped at `high`.
- The verifier may only drop or lower findings, never add or raise. If a reviewer or the verifier
  fails, keep the findings so far and record an error (run is incomplete).
- Team knowledge goes only to the `standards` reviewer; symlinks and > 30,000 chars are refused.
- Reports never contain secret values or plan attribute values, only names and addresses.
- Pin Actions and linter images by commit SHA / digest.
- Report text from reviewed code is untrusted: keep mentions, links and HTML disabled.
- README style: short plain sentences, tables for options. Update README when inputs change.

## End of session
Update `docs/STATUS.md`: move finished items to Done (with commit), adjust Next, note open questions.
