# Kubernetes

- no readiness probe, so traffic reaches pods that are not ready
- a liveness probe that depends on another service and can cause restart loops
- one replica, or no disruption budget, for something that looks important
- memory requests and limits that are missing or do not fit together
- workloads that can reach more of the cluster API than they need
