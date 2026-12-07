#!/bin/bash
# Query Argo Workflows by CI-lane name prefix and date range
# Usage: ./query_workflow_template.sh <name-prefix> [days]
#   name-prefix: Lane workflow prefix (e.g., cb-pbx-web-, cb-armor-)
#   days: number of days to look back (default: 30)

NAME_PREFIX=${1}
DAYS=${2:-30}
KUBECTL_SERVER="${KUBECTL_SERVER:-http://traefik-ardenone-cluster:8001}"
NAMESPACE="${NAMESPACE:-ci}"

if [ -z "$NAME_PREFIX" ]; then
    echo "Error: Name prefix is required"
    echo "Usage: $0 <name-prefix> [days]"
    echo "Example: $0 cb-pbx-web- 30"
    exit 1
fi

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
    print(f"Found {len(workflows)} {name_prefix}* workflows:")
    print("-" * 80)
    for name, status, created in workflows:
        print(f"{name:50} | {status:10} | {created}")
else:
    print(f"No {name_prefix}* workflows found in the last {days} days")
PYEOF
