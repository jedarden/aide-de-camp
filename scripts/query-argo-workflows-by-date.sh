#!/usr/bin/env bash
# query-argo-workflows-by-date.sh
# Query Argo Workflows filtered by workflow-name prefix and creation date.
#
# CI runs on the ardenone-cluster Argo Workflows `ci` lane (iad-ci is retired).
# Lane Workflows are created by the ci-generic Sensor over shared templates
# (`container-build`, `rust-verify`, ...) and carry no
# `workflows.argoproj.io/workflow-template` label, so filter by name prefix
# (e.g. `cb-pbx-web-`, `cb-declarative-config-`). Read-only proxy; no kubeconfig.
#
# Usage: ./query-argo-workflows-by-date.sh <name-prefix> <days-ago>

set -euo pipefail

NAME_PREFIX="${1:-cb-pbx-web-}"
DAYS_AGO="${2:-30}"
KUBECTL_SERVER="${KUBECTL_SERVER:-http://traefik-ardenone-cluster:8001}"
NAMESPACE="${NAMESPACE:-ci}"

# Calculate date threshold
SINCE_DATE=$(date -u -d "${DAYS_AGO} days ago" +"%Y-%m-%dT%H:%M:%SZ" 2>/dev/null || date -u -v-"${DAYS_AGO}"d +"%Y-%m-%dT%H:%M:%SZ")

echo "Querying workflows with name prefix: ${NAME_PREFIX}"
echo "Date range: ${SINCE_DATE} to present"
echo "Server/namespace: ${KUBECTL_SERVER} / ${NAMESPACE}"
echo "---"

# Execute query
kubectl --server="${KUBECTL_SERVER}" \
  get workflows -n "${NAMESPACE}" \
  -o json | \
jq --arg since "$SINCE_DATE" --arg prefix "$NAME_PREFIX" \
  '.items | map(select((.metadata.name | startswith($prefix)) and ((.metadata.creationTimestamp // "") >= $since))) |
   {count: (. | length), workflows: [.[] | {name: .metadata.name, created: .metadata.creationTimestamp, phase: .status.phase}]}'

echo "---"
echo "Query complete."
