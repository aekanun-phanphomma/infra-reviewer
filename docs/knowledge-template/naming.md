# Naming

<!-- Example rules. Replace them with your own. -->

- Resource names use lower case and hyphens: `<team>-<app>-<env>-<purpose>`, for example
  `payments-api-prod-db`. Wrong: `PaymentsDB`, `db1`.
- `<env>` is one of `dev`, `staging`, `prod`.
- Kubernetes namespaces match the team name.

A broken naming rule is `low`, unless the name hides which environment a resource belongs to: then `medium`.
