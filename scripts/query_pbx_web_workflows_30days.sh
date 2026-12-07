#!/usr/bin/env bash
#
# Query pbx-web image-build workflows from the last 30 days.
# Uses jq post-processing for date filtering since kubectl field selectors
# do not support inequality operators on creationTimestamp.
#
# CI runs on the ardenone-cluster Argo Workflows `ci` lane (iad-ci is retired:
# unschedulable since 2026-11-30, hard stop 2026-12-08). The lane builds
# pbx-web through the shared `container-build` template from the ci-generic
# Sensor, so its Workflows are named `cb-pbx-web-<sha>` and carry no
# `workflows.argoproj.io/workflow-template` label: filter by name prefix.
# Access is the credential-free, read-only kubectl proxy; no kubeconfig.
#
# Usage: ./scripts/query_pbx_web_workflows_30days.sh [output-file]
# Env:   KUBECTL_SERVER (default http://traefik-ardenone-cluster:8001)
#        NAMESPACE      (default ci)
#        NAME_PREFIX    (default cb-pbx-web-)
#

set -euo pipefail

KUBECTL_SERVER="${KUBECTL_SERVER:-http://traefik-ardenone-cluster:8001}"
NAMESPACE="${NAMESPACE:-ci}"
NAME_PREFIX="${NAME_PREFIX:-cb-pbx-web-}"

# Calculate cutoff date (30 days ago in ISO 8601 format)
CUTOFF_DATE=$(date -u -d "30 days ago" +"%Y-%m-%dT%H:%M:%SZ" 2>/dev/null || date -u -v-30d +"%Y-%m-%dT%H:%M:%SZ")
OUTPUT_FILE="${1:-/home/coding/scratch/pbx-web-filtered-test.json}"

echo "Querying ${NAME_PREFIX}* workflows from the last 30 days..."
echo "Server/namespace: ${KUBECTL_SERVER} / ${NAMESPACE}"
echo "Cutoff date: ${CUTOFF_DATE}"
echo "Output file: ${OUTPUT_FILE}"

# Fetch all workflows, keep the pbx-web ones, and filter by date using jq
kubectl --server="${KUBECTL_SERVER}" get workflows \
  -n "${NAMESPACE}" \
  -o json | jq \
  --arg cutoff "${CUTOFF_DATE}" \
  --arg prefix "${NAME_PREFIX}" \
  '[.items[] | select(.metadata.name | startswith($prefix))] as $wf |
  {
    cutoff_date: $cutoff,
    query_time: now | todate,
    total_workflows: ($wf | length),
    filtered_workflows: ([$wf[] | select(.metadata.creationTimestamp >= $cutoff)] | length),
    workflows_removed: ([$wf[] | select(.metadata.creationTimestamp < $cutoff)] | length),
    items: [$wf[] | select(.metadata.creationTimestamp >= $cutoff)]
  }' > "${OUTPUT_FILE}"

# Display results
TOTAL=$(jq -r '.total_workflows' "${OUTPUT_FILE}")
FILTERED=$(jq -r '.filtered_workflows' "${OUTPUT_FILE}")
REMOVED=$(jq -r '.workflows_removed' "${OUTPUT_FILE}")

echo "30-Day Workflow Filtering Results"
echo "==================================="
echo "Total workflows (before filtering): ${TOTAL}"
echo "Filtered workflows (last 30 days): ${FILTERED}"
echo "Workflows removed (older than 30 days): ${REMOVED}"
echo ""
echo "Filtered data saved to: ${OUTPUT_FILE}"

# Edge case: no workflows found
if [ "${TOTAL}" -eq 0 ]; then
    echo ""
    echo "NOTE: No ${NAME_PREFIX}* workflows found in ${NAMESPACE}."
    echo "This is expected if:"
    echo "  - pbx-web's hook has not yet been switched to the ci lane (move-list row 19)"
    echo "  - All workflow runs have been garbage collected (lane TTL)"
    echo "  - You're querying the wrong cluster/namespace"
fi
