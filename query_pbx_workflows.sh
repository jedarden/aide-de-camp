#!/bin/bash
# Query pbx-web CI-lane workflows from the last 30 days
# Usage: ./query_pbx_workflows.sh [days]
#   days: number of days to look back (default: 30)

DAYS=${1:-30}
KUBECTL_SERVER="${KUBECTL_SERVER:-http://traefik-ardenone-cluster:8001}"
NAMESPACE="${NAMESPACE:-ci}"
NAME_PREFIX="${NAME_PREFIX:-cb-pbx-web-}"

# Use a temporary file for the JSON output
TMPFILE=$(mktemp)
trap "rm -f $TMPFILE" EXIT

kubectl --server="$KUBECTL_SERVER" get workflows -n "$NAMESPACE" -o json > "$TMPFILE" 2>/dev/null

python3 - "$DAYS" "$NAME_PREFIX" "$TMPFILE" <<'PYEOF'
import sys
import json
from datetime import datetime, timedelta

days = int(sys.argv[1])
name_prefix = sys.argv[2]
tmpfile = sys.argv[3]

with open(tmpfile, 'r') as f:
    data = json.load(f)

cutoff_date = (datetime.now() - timedelta(days=days)).strftime('%Y-%m-%dT%H:%M:%SZ')

print(f"Query: {name_prefix}* workflows from last {days} days")
print(f"Cutoff date: {cutoff_date}")
print()

workflows = []
for wf in data['items']:
    name = wf.get('metadata', {}).get('name', '')
    if name.startswith(name_prefix):
        created = wf['metadata']['creationTimestamp']
        name = wf['metadata']['name']
        status = wf.get('status', {}).get('phase', 'Unknown')
        if created >= cutoff_date:
            workflows.append((name, status, created))

if workflows:
    print("Found workflows:")
    print("-" * 80)
    for name, status, created in workflows:
        print(f"{name:50} | {status:10} | {created}")
else:
    print(f"No {name_prefix}* workflows found in the last {days} days")
PYEOF
