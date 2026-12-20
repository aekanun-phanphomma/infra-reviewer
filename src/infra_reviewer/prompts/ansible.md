# Ansible

- tasks that change something on every run, such as shell without `creates` or `changed_when`
- a firewall enabled before SSH is allowed
- service configuration changed without a handler to reload it
- secrets that would show in logs because `no_log` is missing
- risky changes applied to all hosts at once, with no `serial`
