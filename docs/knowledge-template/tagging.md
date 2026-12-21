# Tagging

<!-- Example rules. Replace them with your own. -->

Every taggable cloud resource has these tags (Kubernetes objects: labels):

| Tag | Example | Why |
|---|---|---|
| `owner` | `team-payments` | Who to page |
| `environment` | `prod` | Cost reports and access rules |
| `cost-center` | `cc-1234` | Billing |

A missing `owner` or `environment` tag on a `prod` resource is `medium`; any other missing tag is `low`.
Tags set once through a provider's `default_tags` count as set.
