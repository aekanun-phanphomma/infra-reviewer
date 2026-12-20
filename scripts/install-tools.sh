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
copy prom/prometheus:v3.17.0@sha256:a6f2ddb4d32d78318cb4b13444db5bc15121785be19b74599ae1067a9a20761c /bin/promtool

python -m pip install --quiet "checkov==3.4.15"
# ansible-lint gets its own environment so its pins cannot clash with Checkov's
python -m venv "$bin/../ansible-lint"
"$bin/../ansible-lint/bin/pip" install --quiet "ansible-lint==26.11.1"
ln -sf "$bin/../ansible-lint/bin/ansible-lint" "$bin/ansible-lint"
