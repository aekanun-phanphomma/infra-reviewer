# Helm

This file can be a template, values.yaml or Chart.yaml.

- defaults in values.yaml that are unsafe for production (debug on, one replica, no resources)
- secrets stored as plain values instead of a reference to a secret store
- an image tag that is mutable, or empty with no fallback
- resources, probes, replicas or securityContext that cannot be set through values
- template logic that breaks or renders invalid YAML when an optional value is missing
- a dependency chart pinned to a range instead of a version
- the Kubernetes checks also apply to what a template renders
