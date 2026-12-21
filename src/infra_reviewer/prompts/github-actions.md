# GitHub Actions

- `${{ github.event.* }}`, `${{ github.head_ref }}` or other untrusted input written straight into a `run:` script (script injection); pass it through `env:` instead
- untrusted pull request code running with secrets or write access (`pull_request_target`, `workflow_run`)
- `permissions` not set, or wider than the job needs
- third-party actions not pinned to a full commit SHA
- deploys that can run before tests pass, or two deploys that can run at once (no `concurrency`)
- a production deploy without an `environment` that has protection rules
- long-lived cloud keys in secrets where OIDC would do
- slow steps with no cache, and jobs with no `timeout-minutes`
