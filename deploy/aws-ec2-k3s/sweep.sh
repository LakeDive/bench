#!/usr/bin/env bash
# Terminate every server of this example whose LDBENCH_EXPIRES_AT has passed, of any run. Run it on a schedule, from
# somewhere else than the load generator. A server whose expiry cannot be read is reported, never terminated. Fails
# when one is left that needs a look.
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
found=$(ec2 describe-instances --filters "Name=tag-key,Values=ldbench:run-id" \
  "Name=instance-state-name,Values=pending,running,stopping,stopped" \
  --query "Reservations[].Instances[].[InstanceId,Tags[?Key=='ldbench:expires-at'].Value|[0]]")
now=$(date +%s)
failed=0
while read -r id expires; do
  [ -n "$id" ] || continue
  if ! end=$(epoch "$expires"); then
    echo "server $id: cannot read its expiry '$expires', look at it yourself" >&2
    failed=1
  elif [ "$end" -le "$now" ]; then
    echo "server $id: expired at $expires, terminating it"
    # one by one: a protected server must not keep the others alive
    ec2 terminate-instances --instance-ids "$id" </dev/null >/dev/null || failed=1
  else
    echo "server $id: runs until $expires"
  fi
done <<<"$found"
exit "$failed"
