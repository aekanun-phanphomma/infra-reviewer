# Built-in Kubernetes rules, run by Conftest on every changed manifest.
# "deny" gives a high finding, "warn" a medium one (both block at the default --fail-on medium).
# Each message starts with its rule id, which becomes the finding's rule.
package infra_reviewer.kubernetes

import rego.v1

workloads := {"Deployment", "StatefulSet", "DaemonSet", "ReplicaSet", "ReplicationController", "Job"}

# The pod spec of a Pod, a workload or a CronJob. Undefined for anything else.
pod_spec := input.spec if input.kind == "Pod"

pod_spec := input.spec.template.spec if input.kind in workloads

pod_spec := input.spec.jobTemplate.spec.template.spec if input.kind == "CronJob"

containers contains c if {
	some c in pod_spec.containers
}

containers contains c if {
	some c in pod_spec.initContainers
}

name := object.get(input, ["metadata", "name"], "?")

# An image pinned by digest is fine. Otherwise the last path part needs a tag,
# because "registry:5000/app" has a colon that is not a tag.
untagged(image) if {
	not contains(image, "@")
	parts := split(image, "/")
	not contains(parts[count(parts) - 1], ":")
}

floating(image) if untagged(image)

floating(image) if endswith(image, ":latest")

warn contains msg if {
	some c in containers
	floating(c.image)
	msg := sprintf("IR_K8S_001: %s %s: container %s uses image %q without a fixed tag", [input.kind, name, c.name, c.image])
}

warn contains msg if {
	some c in containers
	not c.resources.limits
	msg := sprintf("IR_K8S_002: %s %s: container %s sets no resources.limits", [input.kind, name, c.name])
}

deny contains msg if {
	some c in containers
	c.securityContext.privileged == true
	msg := sprintf("IR_K8S_003: %s %s: container %s runs privileged", [input.kind, name, c.name])
}

deny contains msg if {
	pod_spec.hostNetwork == true
	msg := sprintf("IR_K8S_004: %s %s uses the host network", [input.kind, name])
}
