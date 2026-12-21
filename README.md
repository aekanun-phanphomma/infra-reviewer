# Infra Reviewer

A merge gate for infrastructure code. Real linters decide what is right or wrong,
then an LLM adds the judgement calls a senior engineer would make: cost, blast radius,
missing rollback. Think of it as a unit test for your Terraform, pipelines and manifests.

| Files | Checked by | Also reviewed by AI |
|---|---|---|
| Terraform | Checkov, Conftest policies | yes |
| Dockerfile | hadolint, Checkov | yes |
| Docker Compose | `docker compose config` | yes |
| GitHub Actions | actionlint, Checkov | yes |
| Azure Pipelines | Checkov | yes |
| Ansible | ansible-lint, Checkov | yes |
| Kubernetes | kubeconform, Conftest policies, Pluto (old APIs), Checkov | yes |
| Helm | `helm lint`, Pluto on `helm template` output, Checkov | yes |
| Prometheus alerts | promtool | yes |
| Terraform plans (`terraform show -json`) | destroy and replace check | no |
| Every file, any kind | gitleaks (secrets) | no |

Files are recognised by name and content. You do not have to move anything.

## How it works

```mermaid
flowchart TD
    files["Files changed in the pull request"] --> classify["Recognise each file"]
    classify --> linters["Run the linters for that kind"]
    linters --> reviewers["AI reviewers in parallel:<br/>security, reliability, cost<br/>(+ standards from your knowledge files)"]
    prompts["Prompts and knowledge in .md files,<br/>tunable by your team"] --> reviewers
    reviewers --> merge["Orchestrator: one finding per line,<br/>findings without a real line dropped"]
    merge --> verify["Verifier: may drop or soften,<br/>never add or raise"]
    reviewers <--> model["OpenAI, Azure OpenAI<br/>or Claude on Amazon Bedrock"]
    verify --> report["Decision, and a comment<br/>on the pull request"]
    report --> pass["0: passed"]
    report --> block["1: blocked"]
    report --> incomplete["2: not completed,<br/>never counted as a pass"]
```

## Use it in a pipeline

The setup is the same for every provider: pick `provider`, pick `model`, give it an identity.

**Azure OpenAI, no API key** (the identity needs the role *Cognitive Services OpenAI User*)

```yaml
name: Infra review
on: pull_request
permissions:
  contents: read
  id-token: write
  pull-requests: write # for the comment with the result
jobs:
  review:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
        with:
          fetch-depth: 0
      - uses: azure/login@v3
        with:
          client-id: ${{ vars.AZURE_CLIENT_ID }}
          tenant-id: ${{ vars.AZURE_TENANT_ID }}
          subscription-id: ${{ vars.AZURE_SUBSCRIPTION_ID }}
      - uses: aekanun-phanphomma/infra-reviewer@main
        with:
          provider: azure
          endpoint: https://YOUR-RESOURCE.openai.azure.com
          model: YOUR-DEPLOYMENT
```

**Claude on Amazon Bedrock, no API key** (the role needs `bedrock-mantle:CreateInference`).
Replace the last two steps with:

```yaml
      - uses: aws-actions/configure-aws-credentials@v6
        with:
          role-to-assume: ${{ vars.AWS_ROLE_ARN }}
          aws-region: us-east-1
      - uses: aekanun-phanphomma/infra-reviewer@main
        with:
          provider: aws
```

**OpenAI, or any provider with a key.** `id-token: write` and the login step are not needed:

```yaml
      - uses: aekanun-phanphomma/infra-reviewer@main
        with:
          api-key: ${{ secrets.OPENAI_API_KEY }}
```

| `provider` | `model` | Login |
|---|---|---|
| `openai` (default) | default `gpt-6-luna` | `api-key` |
| `azure` | deployment name, required | identity, or `api-key` |
| `aws` | default `anthropic.claude-haiku-5-5`; for more depth `anthropic.claude-sonnet-5-5` | identity, or `api-key` and `region` |

Enable the model in your own cloud account first; Bedrock grants access per model.

To make the review mandatory, add the job as a required status check in your branch rules.
Use a commit SHA instead of `@main` to pin the version.

### The result on your pull request

The report appears as one comment on the pull request, updated on every push, so a developer sees
what to fix without opening the logs. It is also in the job summary. The comment needs
`pull-requests: write`; without it, as on pull requests from forks, the job logs a warning and the
check still passes or blocks as usual. Turn the comment off with `comment: "false"`.

### Terraform plans: what will be destroyed

Files show what changed. The plan shows what will happen. Give the Action the plan as JSON:

```yaml
      - run: terraform plan -out plan.out && terraform show -json plan.out > plan.json
      - uses: aekanun-phanphomma/infra-reviewer@main
        with:
          plan: plan.json
          environment: prod   # the plan file's own path rarely matches the config's globs
```

Every resource that will be destroyed or replaced is listed, with the field that forces a replacement.
For types that hold data or identity, such as databases, buckets, keys, DNS zones and resource groups,
it is `critical`. Only addresses and attribute names reach the report, never values.
Add your own types with `stateful_types` in the config below.

### Results in GitHub code scanning

Every run writes SARIF 2.1.0 and JSON. To see findings in the Security tab, add
`security-events: write` and upload the file named by the `sarif` output with
`github/codeql-action/upload-sarif` (pin it by commit SHA).

### What blocks a merge

Linter, plan and secret findings from `medium` up and AI findings from `high` up. Change this with `fail-on` and
`ai-fail-on` (`low`, `medium`, `high`, `never`). Only checks that cannot be talked
round give `critical`: secrets and data-holding resources about to be destroyed. A `critical` always
blocks, whatever these settings say, unless it is accepted by fingerprint (below). The AI can say `high` at most.
A good way to start is `ai-fail-on: never`: the team sees the AI comments for a while before they can block anyone.

| Input | Default | Meaning |
|---|---|---|
| `path` | `.` | Folder to review |
| `plan` | | Plan JSON files, one per line |
| `environment` | | Environment of everything reviewed, such as `prod` |
| `fail-on` / `ai-fail-on` | `medium` / `high` | Lowest severity that blocks |
| `comment` | `true` | Show the report as a pull request comment |
| `max-tokens`, `price` | `500000`, | AI budget and cost display |

| Output | Meaning |
|---|---|
| `sarif` | Path of the SARIF 2.1.0 report |
| `json` | Path of the JSON report, with the decision and every fingerprint |

| Exit code | Meaning |
|---|---|
| 0 | Passed |
| 1 | Blocking findings |
| 2 | The review could not be completed, for example a failed login. Never counted as a pass |

### What it costs

Every report ends with the tokens used. Set `price` to your provider's current rate to see the cost too:

```yaml
          max-tokens: "200000"
          price: 0.10/0.50   # USD per million tokens, input/output
```

`max-tokens` is the budget for one run (default 500,000; `0` for no limit). When it would be passed,
no more files are sent, and the review fails and lists the files it skipped. Input is
estimated before sending, so a run can end slightly over. Unchanged files come from the cache and cost nothing.

Each file is read by every AI reviewer, then checked once more by the verifier when there are
findings. With the default three reviewers, expect about 3 to 4 times the tokens of a single pass.
To spend less, list fewer reviewers or turn the verifier off (see below).

## Tune it for your team

Add files to `.infra-reviewer/prompts/` in the reviewed folder:

| File | Effect |
|---|---|
| `_context.md` | Added to every prompt. Describe your environment, budget and rules here |
| `terraform.md`, `helm.md`, ... | Replaces the [built-in prompt](src/infra_reviewer/prompts) for that kind |
| `_base.md` | Replaces the general instructions |
| `reviewers/security.md`, `reviewers/reliability.md`, ... | Replaces a reviewer's focus. Add `reviewers/<name>.md` to create your own reviewer |
| `_verify.md` | Replaces the verifier's instructions |

The answer format (`_output.md`) is not tunable, because the checks that drop invented findings depend on it.

### AI reviewers and the verifier

Each file goes to several reviewers at the same time, each with one focus:

| Reviewer | Looks for |
|---|---|
| `security` | Who can reach, read, change or delete it; secrets; encryption; least privilege |
| `reliability` | Outages and data loss: single points of failure, unsafe rollouts, missing health checks, backups |
| `cost` | Waste and spend that can grow without limit |
| `standards` | Your team's rules from `.infra-reviewer/knowledge/`. Runs only when that folder has files |
| `general` | All of the above in one pass. Use it alone to save tokens |

Their findings are merged with no model: one finding per line, the most severe one, labelled with
every reviewer that flagged that line. A verifier then reads the merged list. It may keep a finding,
drop it or lower its severity. It cannot add one or raise one, and a finding it does not list is
dropped. If a reviewer or the verifier fails, the findings so far are still shown and the review is
marked not completed.

Each reviewer also sees the file's environment, a summary of any Terraform plan, and what the
linters already reported, so it does not repeat them.

Choose reviewers in `.infra-reviewer/config.yaml`:

```yaml
ai:
  reviewers: [security, reliability]   # default: security, reliability, cost
  verify: true                         # default: true
```

### Team knowledge: naming, tagging and other standards

Put short `.md` files in `.infra-reviewer/knowledge/`, for example `naming.md` and `tagging.md`.
When the folder has files, the `standards` reviewer checks each file against them, and only against
them. The other reviewers do not see them. Start from the [templates](docs/knowledge-template).
Keep them short: the folder is limited to 30,000 characters, and links are refused.

### Policies

Built-in [Rego policies](src/infra_reviewer/policies) run with Conftest:

| Rule | Checks | Severity |
|---|---|---|
| `IR_K8S_001` | Image has no tag, or uses `latest` | medium |
| `IR_K8S_002` | Container sets no `resources.limits` | medium |
| `IR_K8S_003` | Container runs privileged | high |
| `IR_K8S_004` | Pod uses the host network | high |
| `IR_TF_001` | S3 public access block turns a setting off | high |
| `IR_TF_002` | Security group opens SSH or RDP to the internet | high |

Add your own `.rego` files to `.infra-reviewer/policies/`. Any package name works.
A `deny` rule gives a high finding, a `warn` rule a medium one. Both block with the default `--fail-on medium`.
Start the message with an id, such as `"ACME_001: ..."`, and it becomes the rule name.
Terraform files are read with `--parser hcl2`, Kubernetes files with `--parser yaml`.

Pluto reports Kubernetes APIs that are deprecated (medium) or removed (high).
Charts are rendered with `helm template` first. Set your cluster version in
`.infra-reviewer/config.yaml`, in quotes. Without it, Pluto uses its own default, which is old:

```yaml
kubernetes:
  target_version: "1.33"
```

The linters keep reading their own files, such as `.checkov.yaml`, `.ansible-lint` and `.hadolint.yaml`.

### Environments: stricter rules for prod

`.infra-reviewer/config.yaml` names your environments by path and sets the gate for each.
A setting that is wrong or unknown stops the review, so a typo cannot quietly weaken it.

```yaml
environments:
  prod: ["envs/prod/*", "clusters/prod/*"]
  dev: ["envs/dev/*"]
gate:
  prod:
    fail_on: low        # every linter finding blocks in prod
    ai_fail_on: medium
    max_changes: 20     # a plan that changes more resources is blocked
stateful_types:         # extra regular expressions, matched to the whole resource type
  - "aws_memorydb_cluster"
```

Environments without a `gate` entry use `fail-on` and `ai-fail-on`. A `gate` entry can only be stricter
than those; a looser one is ignored. With `environment: prod` in the
Action, everything counts as prod.

### Accept a finding, with a reason and an end date

When a finding is a known and accepted risk, add it to `.infra-reviewer/suppressions.yaml`:

```yaml
- rule: CKV_AWS_18            # by rule, for files that match path
  path: "envs/sandbox/*"
  reason: Sandbox buckets are deleted every night
  owner: platform-team
  expires: 2027-03-31
- fingerprint: "3f9c0a1b2c3d4e5f"   # one exact finding, in quotes, from the JSON or SARIF report
  reason: Database is being moved to Aurora, data copied, see CHG-1234
  owner: dba-team
  expires: 2027-01-15
```

Every entry needs `reason`, `owner` and `expires`. After that date the finding blocks again.
Accepted and expired entries are listed in every report, so nothing is hidden.
A `critical` finding can only be accepted by its fingerprint, never by a rule.
The fingerprint stays the same when lines move, and changes when the problem changes.

A pull request can edit these files, its policies and its config, and so weaken its own review.
Protect `.infra-reviewer/`, and the workflow, with `CODEOWNERS`. The tool limits the damage on its own too:

- Environment settings can make the gate stricter, never looser, and a `critical` always blocks.
- A team Rego rule runs apart from the built-in ones, so it cannot switch them off.
- `.gitleaksignore` is not read, and a `gitleaks:allow` comment is itself a blocking finding.
- Links in `.infra-reviewer/` stop the review, so it cannot read files from elsewhere.

Inline skip comments of other linters, such as `#checkov:skip` and `# hadolint ignore`, still work.
Review them like any other change.

## Run it on your machine

```bash
pip install "infra-reviewer[azure,aws] @ git+https://github.com/aekanun-phanphomma/infra-reviewer"
infra-reviewer review .        # linters only, nothing leaves your machine
infra-reviewer review . --ai   # also asks the model
infra-reviewer review . --plan plan.json --environment prod --sarif out.sarif --json out.json
infra-reviewer runbook alerts.yml --alert CheckoutErrorsHigh --depends-on payments
```

Set `INFRA_REVIEWER_PROVIDER`, `INFRA_REVIEWER_MODEL`, `INFRA_REVIEWER_ENDPOINT` and
`INFRA_REVIEWER_API_KEY` the same way as the inputs above. Without a key, Azure uses `az login` or a
managed identity (set `AZURE_CLIENT_ID` for a user-assigned one) and AWS uses its normal credential
chain with `AWS_REGION`. Linters you have not installed are listed as "Not checked";
`--require-tools` turns that into a failure.

## Security

- Prefer the cloud identity over an API key: it is short-lived and there is nothing to leak.
  Limit the trust policy to your repository, and the role to calling the model.
- Trigger it with `pull_request`, never `pull_request_target`. Linters read config files from the
  reviewed code, and that trigger would hand your secrets to pull requests from strangers.
- Linters run without your API key or cloud variables, and Python files in the reviewed repository
  are not imported by this tool.
- The GitHub token is only given to the step that writes the comment, after the linters have finished.
  Mentions, links and HTML from the reviewed code are disabled in the report.
- The actions and linter images used here are pinned by hash.
- A file can contain text that tries to talk the AI into approving it. The prompt tells the model to
  ignore that, but it is not a guarantee. The linters cannot be talked out of a finding.

## How AI mistakes are contained

- Each AI finding must quote a line that really exists in the file. Otherwise it is dropped.
- A verifier may drop or soften the reviewers' findings, but never add one or raise its severity.
- An answer that cannot be read fails the review. It does not pass it.
- Answers are cached, so an unchanged file with unchanged prompts costs no tokens.
- With `--changed-since`, a large file is sent as its changed lines with 20 lines around each change.
  New files and files under 200 lines are sent whole. Real line numbers are kept.
- A few related files are sent as context only: `values.yaml` for a Helm chart, Services next to a
  Deployment or StatefulSet, `variables.tf` and `outputs.tf` next to a Terraform file.
  They are redacted too, and a finding that quotes them, or a line that was not sent, is dropped.

## Limits

- The AI can still be wrong or miss things. It supports human review and does not replace it.
- With AI on, file contents go to the provider you choose. Passwords and keys are redacted first, on a best-effort basis.
- It comments on infrastructure cost choices but does not calculate cloud prices.
- Pull requests from forks get no secrets or cloud identity, so the AI review fails there.
- The Action needs a Linux runner with Docker, Helm and Go, such as `ubuntu-latest`. Pluto is built
  with `go install` on each run, which adds time.

## Development

```bash
pip install -e ".[dev]"
pytest
```

Tests for linters that are not installed are skipped. CI runs all of them.

## License

[MIT](LICENSE)
