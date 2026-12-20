# Helm

This file can be a template, values.yaml or Chart.yaml.

- defaults in values.yaml that are unsafe for production
- secrets stored as plain values
- an image tag that is mutable, or empty with no fallback
- resources, probes or replicas that cannot be set through values
- template logic that breaks when an optional value is missing
