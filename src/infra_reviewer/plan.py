"""Read a Terraform or OpenTofu plan and flag what a reviewer must not miss.

Input is the output of `terraform show -json plan.out`. No cloud login is needed here.
Only resource addresses and attribute names reach the report, never values.
"""
import json
import re
from collections import Counter
from pathlib import Path

from .models import Finding

# Types that hold data or identity: losing one is an outage or data loss, not a redeploy
STATEFUL = [
    r"aws_(db_instance|rds_cluster|rds_cluster_instance|dynamodb_table|s3_bucket|efs_file_system"
    r"|ebs_volume|elasticache_\w+|kms_key|route53_zone|secretsmanager_secret|docdb_cluster"
    r"|neptune_cluster|redshift_cluster|opensearch_domain|elasticsearch_domain|backup_vault"
    r"|ecr_repository|cloudwatch_log_group)",
    r"azurerm_(resource_group|(mssql|sql|postgresql|postgresql_flexible|mysql|mysql_flexible|mariadb)_\w+"
    r"|cosmosdb_\w+|storage_account|storage_container|storage_share|key_vault|key_vault_\w+"
    r"|managed_disk|redis_cache|dns_zone|private_dns_zone|recovery_services_vault"
    r"|container_registry|log_analytics_workspace|kubernetes_cluster)",
    r"google_(project|sql_database_instance|sql_database|storage_bucket|bigquery_dataset|bigquery_table"
    r"|kms_crypto_key|kms_key_ring|dns_managed_zone|compute_disk|spanner_\w+|bigtable_\w+"
    r"|redis_instance|filestore_instance|container_cluster)",
    r"kubernetes_(namespace|persistent_volume|persistent_volume_claim)(_v1)?",
]


def _action(actions: list[str]) -> str:
    if "delete" in actions and "create" in actions:
        return "replace"
    if actions == ["delete"]:
        return "destroy"
    if actions in (["no-op"], ["read"]):
        return "none"
    return actions[0] if actions else "none"  # create, update, forget


def _path(parts: list) -> str:
    return "".join(f"[{p}]" if isinstance(p, int) else f".{p}" for p in parts).lstrip(".")


def read_plan(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"{path}: not a plan in JSON form ({error})") from error
    if not isinstance(data, dict) or "format_version" not in data:
        raise ValueError(f"{path}: not the output of `terraform show -json`")
    if data.get("errored"):
        raise ValueError(f"{path}: the plan failed, so it cannot be reviewed")
    if "planned_values" not in data and "resource_changes" not in data:  # state, not a plan
        raise ValueError(f"{path}: this is not a plan (maybe a state file); "
                         "use `terraform show -json plan.out`")
    return data


def review_plan(data: dict, name: str, environment: str = "", max_changes: int | None = None,
                extra_stateful: list[str] = ()) -> tuple[list[Finding], str]:
    """Findings for one plan, and a one-line summary of what it does."""
    stateful = re.compile("|".join(f"(?:{p})" for p in [*STATEFUL, *extra_stateful]))
    findings, counts = [], Counter()
    for change in data.get("resource_changes") or []:
        if change.get("mode") != "managed":
            continue
        action = _action(change.get("change", {}).get("actions", []))
        counts[action] += 1
        if action not in ("destroy", "replace"):
            continue
        address, kind = change["address"], change.get("type", "")
        if change.get("deposed"):
            address += f" (deposed object {change['deposed']})"
        keeps_data = bool(stateful.fullmatch(kind))
        if action == "destroy":
            problem = f"Destroys {address}"
        else:
            paths = [_path(p) for p in change["change"].get("replace_paths") or []]
            problem = f"Replaces {address} (destroy and create)"
            if paths:
                problem += f", forced by a change to {', '.join(sorted(set(paths)))}"
        if keeps_data:
            problem += ". It holds data or identity, so this can lose data or break everything that uses it"
        findings.append(Finding(
            name, 1, "critical" if keeps_data else "high", "plan", problem,
            fix="If this is not intended, use a moved block or revert the change; "
                "otherwise back up first and accept it by fingerprint",
            rule=action, resource=address, environment=environment))
    total = sum(n for a, n in counts.items() if a != "none")
    if max_changes is not None and total > max_changes:
        findings.append(Finding(
            name, 1, "high", "plan",
            f"The plan changes {total} resources, more than the limit of {max_changes}"
            + (f" for {environment}" if environment else ""),
            fix="Split the change into smaller pull requests", rule="max-changes",
            environment=environment))
    summary = (f"{name}{f' ({environment})' if environment else ''}: {counts['create']} to add, "
               f"{counts['update']} to change, {counts['destroy']} to destroy, {counts['replace']} to replace")
    if counts["forget"]:
        summary += f", {counts['forget']} to remove from state only"
    return findings, summary
