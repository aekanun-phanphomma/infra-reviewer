# Kubernetes

Security:

- `securityContext` missing `runAsNonRoot`, `readOnlyRootFilesystem`, `allowPrivilegeEscalation: false` or dropped capabilities
- `automountServiceAccountToken` left on for pods that never call the API
- RBAC with wildcards, `cluster-admin`, or secrets access the workload does not need
- a Service of type LoadBalancer or NodePort that exposes an internal component

Reliability:

- no readiness probe, so traffic reaches pods that are not ready
- a liveness probe that depends on another service, or is so strict it causes restart loops
- one replica, or no PodDisruptionBudget, for something that looks important
- a PodDisruptionBudget that blocks every eviction (minAvailable equal to replicas)
- `maxUnavailable` or `maxSurge` that can take every pod down at once during a rollout
- `replicas` set on a Deployment that an HPA also scales (they fight on every apply)
- no anti-affinity or topology spread, so all replicas can land on one node or zone
- no `preStop` or a short `terminationGracePeriodSeconds` for something holding connections
- a ConfigMap or Secret change that does not restart the pods that read it
- memory requests and limits that are missing or do not fit together

Cost:

- requests far above what the workload plausibly needs
