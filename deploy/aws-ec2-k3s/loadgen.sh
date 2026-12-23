#!/usr/bin/env bash
# loadgen.sh start|stop: the small server that runs ldbench, next to the Trino servers but never on one of them.
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
check_run_id
LDBENCH_DEPLOYMENT_ID='' # it belongs to the run, not to one deployment
case "${1:-}" in
start)
  need LDBENCH_EXPIRES_AT LDBENCH_AWS_SUBNET LDBENCH_AWS_SECURITY_GROUP LDBENCH_AWS_LOADGEN_PROFILE
  minutes=$(minutes_left)
  cat >"$work/data" <<EOF
#!/bin/bash
shutdown -P +$minutes
dnf install -y git docker && systemctl enable --now docker
EOF
  launch loadgen loadgen 1 "${LDBENCH_AWS_LOADGEN_TYPE:-c6i.xlarge}" "$LDBENCH_AWS_LOADGEN_PROFILE" "$work/data"
  ;;
stop) terminate loadgen ;;
*) die "usage: loadgen.sh start|stop" ;;
esac
