#!/usr/bin/env bash
# Terminate every server of this example whose LDBENCH_EXPIRES_AT has passed, of any run. Run it on a schedule, from
# somewhere else than the load generator. A server whose expiry cannot be read is reported, never terminated.
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
found=$(ec2 describe-instances --filters "Name=tag-key,Values=ldbench:run-id" \
  "Name=instance-state-name,Values=pending,running,stopping,stopped" \
  --query "Reservations[].Instances[].[InstanceId,Tags[?Key=='ldbench:expires-at'].Value|[0]]")
now=$(date +%s)
expired=() unclear=0
while read -r id expires; do
  [ -n "$id" ] || continue
  if ! end=$(epoch "$expires"); then
    echo "server $id: cannot read its expiry '$expires', look at it yourself" >&2
    unclear=1
  elif [ "$end" -le "$now" ]; then
    expired+=("$id")
  else
    echo "server $id: runs until $expires"
  fi
done <<<"$found"
if [ "${#expired[@]}" -gt 0 ]; then
  echo "terminating ${expired[*]}"
  ec2 terminate-instances --instance-ids "${expired[@]}" >/dev/null
fi
exit "$unclear"
