# Built-in Terraform rules, run by Conftest with --parser hcl2.
# The parser turns `resource "type" "name" { ... }` into
# input.resource[type][name], a list of bodies, and each nested block into a list too.
# as_list() accepts a single object as well, in case a parser version differs.
# Values written as expressions (var.x) arrive as strings such as "${var.x}" and are skipped.
package infra_reviewer.terraform

import rego.v1

as_list(x) := x if is_array(x)

as_list(x) := [x] if is_object(x)

# [name, body] for every resource of a type.
bodies(type) := [[name, body] |
	some name, value in input.resource[type]
	some body in as_list(value)
]

public_access_settings := ["block_public_acls", "block_public_policy", "ignore_public_acls", "restrict_public_buckets"]

deny contains msg if {
	some pair in bodies("aws_s3_bucket_public_access_block")
	[name, body] := pair
	some setting in public_access_settings
	body[setting] == false
	msg := sprintf("IR_TF_001: aws_s3_bucket_public_access_block.%s sets %s = false, so the bucket can become public", [name, setting])
}

world := {"0.0.0.0/0", "::/0"}

admin_ports := {22: "SSH", 3389: "RDP"}

# A port written as a number or a quoted number. Expressions stay undefined.
port_of(x) := x if is_number(x)

port_of(x) := to_number(x) if {
	is_string(x)
	regex.match(`^[0-9]+$`, x)
}

# Protocol -1 (or "all") means every port.
opens(protocol, _, _, _) if protocol in {-1, "-1", "all", "ALL"}

opens(_, from, to, port) if {
	port_of(from) <= port
	port <= port_of(to)
}

world_cidrs(rule) := {cidr |
	some key in ["cidr_blocks", "ipv6_cidr_blocks"]
	some cidr in object.get(rule, key, [])
	cidr in world
}

# Ingress written inside aws_security_group, or as aws_security_group_rule.
ingress_rules contains [address, rule] if {
	some pair in bodies("aws_security_group")
	[name, body] := pair
	some rule in as_list(body.ingress)
	address := sprintf("aws_security_group.%s", [name])
}

ingress_rules contains [address, rule] if {
	some pair in bodies("aws_security_group_rule")
	[name, rule] := pair
	rule.type == "ingress"
	address := sprintf("aws_security_group_rule.%s", [name])
}

deny contains msg if {
	some item in ingress_rules
	[address, rule] := item
	some cidr in world_cidrs(rule)
	some port, service in admin_ports
	opens(object.get(rule, "protocol", ""), object.get(rule, "from_port", ""), object.get(rule, "to_port", ""), port)
	msg := sprintf("IR_TF_002: %s lets %s reach %s (port %d)", [address, cidr, service, port])
}

# The newer one-rule-per-resource form.
deny contains msg if {
	some pair in bodies("aws_vpc_security_group_ingress_rule")
	[name, rule] := pair
	some key in ["cidr_ipv4", "cidr_ipv6"]
	cidr := object.get(rule, key, "")
	cidr in world
	some port, service in admin_ports
	opens(object.get(rule, "ip_protocol", ""), object.get(rule, "from_port", ""), object.get(rule, "to_port", ""), port)
	msg := sprintf("IR_TF_002: aws_vpc_security_group_ingress_rule.%s lets %s reach %s (port %d)", [name, cidr, service, port])
}
