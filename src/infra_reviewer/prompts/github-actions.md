# GitHub Actions

- untrusted pull request code running with secrets or write access
- a token with more permission than the job needs
- deploys that can run before tests pass, or two deploys that can run at once
- slow steps with no cache, and jobs with no timeout
