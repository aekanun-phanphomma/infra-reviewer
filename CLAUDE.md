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
| `cli.py` | argparse entry, `review` and `runbook` commands, exit codes 0/1/2, `--fail-on` levels |
| `classify.py` | find files (git, `--changed-since`) and decide each file's kind; no AI |
| `tools.py` | run real linters (checkov, hadolint, actionlint, ansible-lint, kubeconform, helm, promtool, compose, gitleaks, conftest, pluto) → `Finding` |
| `policies/*.rego` | built-in Conftest rules (Rego v1); ids like `IR_K8S_001` become `Finding.rule` |
| `ai.py` | build prompts, redact secrets, call model, drop findings without a real quoted line, cache answers, token budget |
| `providers.py` | `connect()` → `Model` for openai / azure / aws (Bedrock); `ProviderError` |
| `report.py` | markdown report + token/cost summary |
| `comment.py` | post/update one PR comment (run by the Action, gets the GitHub token only) |
| `runbook.py` | draft a runbook from a Prometheus alert |
| `models.py` | `Finding`, `Review` dataclasses |
| `prompts/*.md` | built-in prompts per kind; `_base.md`, `_output.md`, `_runbook.md` shared |

Tests: `tests/` (`test_review.py` main, `test_providers.py`, `test_comment.py`,
`test_policy.py` = conftest/pluto parsers with fake output,
`test_real_tools.py` = runs real linters, skipped when not installed).
Fixtures that must be blocked by CI: `examples/`.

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
- Exit 2 (incomplete) is never treated as a pass.
- Pin Actions and linter images by commit SHA / digest.
- Report text from reviewed code is untrusted: keep mentions, links and HTML disabled.
- README style: short plain sentences, tables for options. Update README when inputs change.

## End of session
Update `docs/STATUS.md`: move finished items to Done (with commit), adjust Next, note open questions.
