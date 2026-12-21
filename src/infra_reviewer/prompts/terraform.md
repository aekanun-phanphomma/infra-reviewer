# Terraform / OpenTofu

Security:

- networks, databases, storage or management ports reachable from the internet without a clear reason
- IAM or role assignments wider than the resource needs: wildcard actions or resources, admin or owner roles, trust policies any account can assume
- encryption at rest or in transit turned off, or keys managed by hand
- logging or audit trails turned off for storage, load balancers or databases

Reliability:

- `count` over a list whose order can change: one removal replaces everything after it; prefer `for_each`
- a resource renamed or moved into a module without a `moved` block: it is destroyed and recreated
- stateful resources without `lifecycle { prevent_destroy = true }`, deletion protection or backups
- `ignore_changes` that hides real drift, or `create_before_destroy` missing where names must be unique
- a single zone, single instance or single NAT for something that looks like production
- provider or module versions not pinned, or pinned to a branch
- secrets or environment-specific values hard-coded instead of variables

Cost:

- instance sizes or always-on resources that look too large for the stated purpose
- storage, snapshots or logs kept forever (no lifecycle rule or retention)
- autoscaling with no maximum
