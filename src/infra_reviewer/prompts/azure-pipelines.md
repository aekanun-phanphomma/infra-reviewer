# Azure Pipelines

- secrets printed, or passed to pull request builds from forks
- production stages with no environment, approval or condition
- service connections used more widely than needed
- deploys that can run after a failed test stage
- slow steps with no cache, and jobs with no timeout
