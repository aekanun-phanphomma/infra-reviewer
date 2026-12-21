# Infra Reviewer — Product design (enterprise target)

Status: 2026-12-21. Phases 1–4 and most of 5 (reviewers, orchestrator, knowledge folder) are built (branch `claude/quality-gate-phase-1-2`). Phases at the end; `docs/STATUS.md` tracks what is built.

## 1. Goal

A QA gate for infrastructure changes that catches the human errors which cause outages,
breaches and surprise bills, before merge and before apply. It should behave like a careful
senior SRE / DevOps / cloud engineer reviewing every change, and be tunable so a team trusts it.

**Principles (already true today, keep them)**
- Deterministic tools decide what is objectively wrong. The LLM adds judgement, never overrides a tool.
- Every AI claim must point at real evidence (a line today; a plan resource or diff hunk later).
- Fail closed: an incomplete review is never a pass.
- Nothing in the reviewed code can raise its own privileges or weaken its own review.

## 2. Where human error actually happens

The design is driven by these failure classes, not by file types.

| # | Human error | Example | Caught today? |
|---|---|---|---|
| E1 | Destructive change hidden in a small diff | renamed resource → destroy + create of a database | No: files only, no plan |
| E2 | Forced replacement | changing an immutable field (subnet, AZ, engine) | No |
| E3 | Wrong environment / wrong scope | prod values in a dev PR, wildcard IAM, `0.0.0.0/0` | Partly (Checkov) |
| E4 | Secret committed | key in tfvars, values.yaml, pipeline | Partly (redaction only, not reported) |
| E5 | Missing guardrails | no `prevent_destroy`, no backup, no PDB, no resource limits | Partly |
| E6 | Unsafe rollout | `latest` tag, no readiness probe, `maxUnavailable: 100%` | Partly |
| E7 | Cost blow-up | instance size ×10, NAT per AZ, log retention forever | No numbers |
| E8 | Deprecated / removed API | K8s API removed in target version, provider deprecations | No |
| E9 | Pipeline weakening | `pull_request_target`, unpinned actions, `--auto-approve` on prod | Partly (actionlint) |
| E10 | Cross-file mismatch | module output renamed, still used; port in Service ≠ container | No: AI sees one file |
| E11 | Drift / out-of-band change | console change overwritten by apply | No |
| E12 | Observability gap | new service with no alert, alert with no runbook | Partly (runbook command) |

## 3. Gaps found on 2026-12-21 (Phases 1–5 closed context, Terraform, severity, identity, tuning, policy; metrics open)

| Area | Now | Needed |
|---|---|---|
| Context | AI reviews each file alone, whole file | Diff-aware, plus related files (module, values, references) |
| Terraform | Static HCL via Checkov | Plan JSON: actions, replacements, `prevent_destroy`, blast radius |
| Severity | low / medium / high | add `critical`; a separate *confidence* for AI findings |
| Identity | Finding has no stable id | Fingerprint (rule + file + normalized evidence) for suppress / dedupe / trend |
| Tuning | Prompt override files only | Suppressions with reason + expiry + owner, policy packs, per-path rules |
| Output | Markdown + one PR comment | + SARIF, JSON, inline review comments, GitLab / Azure DevOps |
| Policy | Linter defaults | Org rules as code (OPA / Rego via Conftest, Kyverno for K8s) |
| Metrics | Token usage per run | Findings trend, false-positive rate, time-to-fix, top rules |

## 4. Feature set

### 4.1 Must have (enterprise baseline)

**A. Plan-aware Terraform / OpenTofu review** (E1, E2, E7, E11)
- Input: `terraform show -json plan.out` (CLI already produces it; no cloud login needed by us).
- Deterministic checks on the plan:
  - any `delete` or `delete+create` (replace) → listed explicitly, `critical` on stateful types
    (databases, storage, KMS keys, DNS zones, state buckets)
  - replacement cause (`replace_paths`) shown so the author sees *which field* forces it
  - count of resources by action; threshold per environment (e.g. > 20 changes in prod → needs extra approval)
- AI gets a compact plan summary, not the whole JSON, and must cite a resource address.

**B. Diff-aware context for the AI** (E10)
- Send changed hunks + surrounding lines + a small set of related files
  (module the file calls, `values.yaml` for a chart, Service for a Deployment).
- Evidence rule extends to "must quote a line in the diff or a resource address in the plan".
- Saves tokens: unchanged parts of large files are not sent.

**C. Secret detection as a real check** (E4)
- Add Gitleaks (or Trivy's secret scanner) as a linter; a found secret is always blocking.
- Keep the existing redaction before anything is sent to a model.

**D. Policy as code** (E3, E5, E9)
- Built-in policy pack (Rego, run with Conftest) for the rules teams ask for most:
  tags required, no public buckets, encryption on, `prevent_destroy` on stateful resources,
  no `latest` images, resource limits set, approved regions / SKUs only.
- Teams add their own Rego in `.infra-reviewer/policies/`. Policy findings are deterministic, so they can block.

**E. Suppressions and tuning that a security team accepts**
- `.infra-reviewer/suppressions.yaml`: fingerprint or rule + path glob, **reason, owner, expiry date**.
- Expired suppression → finding comes back. Suppressions listed in every report (no silent ignores).
- Per-path severity overrides (e.g. `envs/prod/**` stricter than `sandbox/**`).
- Protect these files with CODEOWNERS (already documented for prompts).

**F. Environment awareness** (E3)
- Map paths / workspaces / branches to environments in config (`envs/prod/** → prod`).
- Rules and thresholds depend on environment; the report header says which environment is affected.

**G. Standard outputs and platforms**
- SARIF 2.1.0 → GitHub code scanning, Azure DevOps, most security dashboards.
- JSON output for other tools; keep Markdown.
- CI: GitHub Actions (now), GitLab CI, Azure Pipelines, Jenkins, Bitbucket — via a container image + CLI.
- Inline review comments on the exact line, in addition to the summary comment.

**H. Deprecation checks** (E8)
- Kubernetes: Pluto or kube-no-trouble against a target cluster version from config.
- Helm: render templates first (`helm template`), then run the K8s checks on the output.

### 4.2 Should have (makes it "senior engineer" grade)

| Feature | Covers | Notes |
|---|---|---|
| Cost delta per PR | E7 | Infracost on the plan; AI explains the biggest deltas. Keep "we do not calculate prices" in README until shipped |
| Blast-radius summary | E1 | From plan + dependency graph: what else depends on the changed resource |
| Rollout safety checks | E6 | K8s: probes, PDB, `maxUnavailable`, HPA vs replicas; pipelines: manual approval before prod apply |
| Pipeline hardening | E9 | Unpinned actions, `pull_request_target`, secrets in logs, `--auto-approve` on prod |
| More file kinds | — | Bicep, CloudFormation, Kustomize, Pulumi (preview JSON), Packer, Argo CD / Flux manifests |
| Image scanning | — | Trivy on images referenced by changed manifests (CVEs, base image age) |
| Observability check | E12 | New Deployment / service with no matching alert or dashboard; alert with no runbook link |
| Model choice per kind | — | Small model for simple files, large model for plans and prod paths |

### 4.3 Could have (later)

- Drift report: scheduled `terraform plan -refresh-only` on main, opens an issue on drift (E11).
- Post-apply verification hook: compare apply result with the reviewed plan.
- Learning loop: a dismissed AI finding (with reason) becomes a suggested suppression or prompt rule.
- Org dashboard: findings by team, rule, environment; false-positive rate per rule.
- IDE / pre-commit hook using the same CLI (linters only, fast, offline).

## 5. Architecture (target)

```mermaid
flowchart TD
    trigger["PR / MR, or pre-commit"] --> collect["Collect: diff, changed files,<br/>plan JSON, environment map"]
    collect --> classify["Classify files and map to environment"]
    classify --> det["Deterministic layer<br/>linters · secrets · policy (Rego) ·<br/>plan analysis · deprecations · cost"]
    classify --> ctx["Context builder<br/>diff hunks + related files + plan summary"]
    det --> ai["AI layer<br/>judgement only, must cite evidence"]
    ctx --> ai
    det --> merge["Merge + dedupe by fingerprint"]
    ai --> merge
    merge --> tune["Apply suppressions, per-path / per-env severity"]
    tune --> gate["Gate decision 0 / 1 / 2"]
    gate --> out["Outputs: PR summary, inline comments,<br/>SARIF, JSON, metrics"]
```

Module changes this implies (current names kept):

| Module | Change |
|---|---|
| `models.py` | `Finding`: add `rule`, `fingerprint`, `confidence`, `environment`, `resource` (plan address) |
| `classify.py` | add environment mapping; new kinds |
| `tools.py` | split per tool into a `tools/` package as it grows; add gitleaks, conftest, pluto, trivy |
| new `plan.py` | parse plan JSON → actions, replacements, summary for the AI |
| new `context.py` | diff hunks + related files for the AI |
| `ai.py` | take context objects instead of whole files; evidence check against diff or plan |
| new `suppress.py` | load, validate, apply suppressions; expiry |
| `report.py` | add SARIF and JSON writers |
| new `config.py` | one `.infra-reviewer/config.yaml`: environments, thresholds, model per kind |

## 6. Configuration (sketch)

Example only — not implemented.

```yaml
# .infra-reviewer/config.yaml
environments:
  prod:    ["envs/prod/**", "clusters/prod/**"]
  staging: ["envs/staging/**"]
gate:
  prod:    {fail_on: low,    ai_fail_on: medium, max_changes: 20}
  default: {fail_on: medium, ai_fail_on: high}
kubernetes:
  target_version: "1.33"
ai:
  model_for: {terraform-plan: large, default: small}
```

```yaml
# .infra-reviewer/suppressions.yaml
- rule: CKV_AWS_18          # S3 access logging
  path: "envs/sandbox/**"
  reason: "Sandbox buckets are deleted nightly"
  owner: platform-team
  expires: 2027-03-31
```

## 7. Security model additions

- Plan JSON can contain secrets (sensitive values are marked but may still appear): redact before the AI.
- Rego policies from the reviewed repo can be edited by the PR: support a policy source pinned
  outside the repo (separate repo / ref) for enterprise use.
- Self-hosted model option already exists (Azure OpenAI, Bedrock); document data residency per provider.
- Audit trail: the JSON report (with suppressions applied and why) is the artifact to keep.

## 8. Success metrics

| Metric | Why |
|---|---|
| Blocking findings later confirmed real (precision) | Trust; target set by the team, measured from dismissals |
| AI findings dismissed as wrong, per rule / kind | Tells where to tune prompts |
| Incidents traced to a change the gate passed | The real goal |
| Median review time and tokens per PR | Cost and developer experience |

## 9. Phases

Agreed order on 2026-12-21: GitHub features first, other CI platforms last.

| Phase | Scope | Status |
|---|---|---|
| 1 | Fingerprint + `critical` + suppressions with expiry; SARIF + JSON; Gitleaks | Built |
| 2 | Terraform plan analysis (destroy / replace / counts) + environment map | Built (plan summary now sent to the AI) |
| 3 | Diff-aware AI context + related files | Built |
| 4 | Policy pack (Conftest / Rego) + K8s deprecations (Pluto) + Helm render | Built |
| 5 | **AI prompt quality**: see §11 | Built except P7 eval set and model per kind |
| 6 | **GitHub depth**: inline review comments, SARIF upload switch in the Action, drift report as a scheduled workflow that opens an issue, cost delta (Infracost) in the PR comment, AI fix as a GitHub suggestion block | Planned |
| 7 | Rollout safety, image scan, observability check, IAM least privilege, risk score per PR | Planned |
| 8 | Learning loop (dismissed findings → tuning), audit log, dashboard | Planned |
| 9 | GitLab / Azure Pipelines / Jenkins via container image | Last |

## 10. References (to verify details before building)

- Terraform plan JSON format: https://developer.hashicorp.com/terraform/internals/json-format
- SARIF in GitHub code scanning: https://docs.github.com/en/code-security/code-scanning/integrating-with-code-scanning/sarif-support-for-code-scanning
- Conftest: https://www.conftest.dev · OPA / Rego: https://www.openpolicyagent.org/docs
- Gitleaks: https://github.com/gitleaks/gitleaks · Trivy: https://trivy.dev
- Pluto: https://github.com/FairwindsOps/pluto · kube-no-trouble: https://github.com/doitintl/kube-no-trouble
- Infracost: https://www.infracost.io/docs/
- Kubernetes deprecated API guide: https://kubernetes.io/docs/reference/using-api/deprecation-guide/

## 11. AI prompt quality (Phase 5 plan)

Prompts only matter for the AI review; destroys, secrets and policies are deterministic.
Review of `src/infra_reviewer/prompts/` on 2026-12-21 (112 lines in total):

| # | Gap | Change |
|---|---|---|
| P1 | The AI is not told what deterministic checks already cover | "Already covered, do not repeat" list in `_base.md` |
| P2 | 4–6 checks per kind | Deeper checklists, e.g. Terraform `count`→`for_each`, missing `moved`, `prevent_destroy`, `ignore_changes`; K8s `securityContext`, PDB vs replicas, HPA vs `replicas`, graceful shutdown; Actions script injection via `${{ github.event.* }}` |
| P3 | No "do not report" list | Style, naming, comments, anything not visible |
| P4 | Environment not in the prompt | Send it in the user message; prod raises severity |
| P5 | No examples | 2–3 good findings per kind |
| P6 | Vague `fix` | Ask for the exact HCL / YAML to change |
| P7 | No way to measure | Golden set of files with known problems; script reports recall and precision per prompt and model |

Build P7 with the prompt changes, so every change is measured, not guessed.

Progress on 2026-12-21 (commit cd814fb): P1, P2, P3, P4, P6 done; P5 has one shared example in
`_output.md`, not per kind; P7 not started.

Also built, beyond P1–P7:

- **Reviewers**: `security`, `reliability`, `cost` read each file in parallel, each with one lens
  (`prompts/reviewers/*.md`). `general` does all three in one pass. Teams can add their own reviewer.
- **Orchestrator**: a merge with no model (one finding per line, highest severity, every reviewer's
  label), then a verifier (`_verify.md`) that may keep, drop or lower, never add or raise.
- **Team knowledge**: `.infra-reviewer/knowledge/*.md` (naming, tagging, incident lessons) goes only to
  a `standards` reviewer. Templates in `docs/knowledge-template/`.
- **Context**: the user message carries the environment, the Terraform plan summary and what the
  linters already reported.
- Config: `ai: {reviewers: [...], verify: bool}`. Cost is about 3–4× one pass with the defaults.

Still open: P7 golden eval set, a model per kind or per reviewer, real-model trial of cost and false positives.
