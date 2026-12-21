#!/usr/bin/env bash
# Installs the linters on a Linux runner that has Docker and Python.
# Docker Compose and Helm already come with GitHub's ubuntu runners.
set -euo pipefail

bin="${1:-$HOME/.local/bin}"
mkdir -p "$bin"
bin="$(cd "$bin" && pwd)"

copy() { # image, path in image
  local id
  id="$(docker create "$1" none)"
  docker cp "$id:$2" "$bin/"
  docker rm "$id" >/dev/null
}

copy rhysd/actionlint:1.7.12@sha256:b1934ee5f1c509618f2508e6eb47ee0d3520686341fec936f3b79331f9315667 /usr/local/bin/actionlint
copy ghcr.io/yannh/kubeconform:v0.8.0@sha256:faffaf43f95aa6425306e1ab8d6fcad72acb9049158f38e574c085ea1ec0f64e /kubeconform
copy hadolint/hadolint:v2.17.0@sha256:fcfb13bca1f605f3eb57d6afe57feb3451d1d4cbdfee1d3bdeeb3e7275b0f569 /bin/hadolint
copy ghcr.io/gitleaks/gitleaks:v8.30.1@sha256:c00b6bd0aeb3071cbcb79009cb16a60dd9e0a7c60e2be9ab65d25e6bc8abbb7f /usr/bin/gitleaks
copy prom/prometheus:v3.17.0@sha256:a6f2ddb4d32d78318cb4b13444db5bc15121785be19b74599ae1067a9a20761c /bin/promtool
copy openpolicyagent/conftest:v0.71.1@sha256:0e77cdf7c1fcde035f3c579e4aaa6664ee2a8be5777eaa9af9f520cdd02280c0 /conftest
# Pluto: built at a fixed version; Go checks the module against its public checksum database
GOBIN="$bin" go install github.com/fairwindsops/pluto/v5/cmd/pluto@v5.24.7

# Each Python linter gets its own environment, so its pins cannot clash with anything else
for tool in checkov==3.4.15 ansible-lint==26.11.1; do
  name="${tool%%==*}"
  python -m venv "$bin/../$name"
  "$bin/../$name/bin/pip" install --quiet "$tool"
  ln -sf "$bin/../$name/bin/$name" "$bin/$name"
done
