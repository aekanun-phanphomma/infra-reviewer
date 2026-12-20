# Terraform

Security:

- networks, databases or storage reachable from the internet without a clear reason
- IAM permissions wider than the resource needs

Operation:

- stateful resources that a small change would replace or destroy
- databases without backups or deletion protection

Cost:

- instance sizes or always-on resources that look too large for the stated purpose
- storage, snapshots or logs kept forever
- never state a price, and say that real usage must be checked before downsizing
