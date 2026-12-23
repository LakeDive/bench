#!/usr/bin/env bash
# Succeeds only when AWS lists no Trino server and no disk of this deployment (by hand: of this run).
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
check_run_id
filter_mine
for look in 1 2; do # a server launched just before a deploy was stopped may show up late
  [ "$look" = 1 ] || sleep 20
  left=$(servers cluster)
  disks=$(ec2 describe-volumes --filters "${mine[@]}" \
    "Name=tag:ldbench:role,Values=cluster" --query "Volumes[].[VolumeId]")
  [ -z "$left$disks" ] || die "run $LDBENCH_RUN_ID still has: $left $disks"
done
echo "nothing is left of run $LDBENCH_RUN_ID"
