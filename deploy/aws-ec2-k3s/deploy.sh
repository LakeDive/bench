#!/usr/bin/env bash
# Launch the servers of one run and start the engine on them. Example, NOT run on AWS yet: see README.md.
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
check_run_id
need LDBENCH_EXPIRES_AT LDBENCH_WORKERS LDBENCH_AWS_SUBNET LDBENCH_AWS_SECURITY_GROUP \
  LDBENCH_AWS_INSTANCE_PROFILE LDBENCH_AWS_INSTANCE_TYPE
k3s_version="v1.34.3+k3s1"
k3s_sha256="f95350e3997165974d1d1406f01aabaf869aed7ca790cc2d83a92a82f26a06c5" # of the x86-64 binary
minutes=$(minutes_left)
existing=$(LDBENCH_DEPLOYMENT_ID='' servers cluster) # of any deployment
[ -z "$existing" ] || die "run $LDBENCH_RUN_ID already has servers: every run needs an LDBENCH_RUN_ID of its own"
token=$(od -An -N24 -tx1 /dev/urandom | tr -d ' \n')

user_data() {
  cat <<EOF
#!/bin/bash
shutdown -P +$minutes
set -euo pipefail
curl -fsSL --retry 5 -o /usr/local/bin/k3s "https://github.com/k3s-io/k3s/releases/download/${k3s_version/+/%2B}/k3s"
echo "$k3s_sha256  /usr/local/bin/k3s" | sha256sum -c -
chmod 755 /usr/local/bin/k3s
(umask 077 && echo "$token" >/etc/ldbench-k3s-token)
systemd-run --unit=k3s -p Restart=always -p Delegate=yes -p KillMode=process -p LimitNOFILE=1048576 \\
  /usr/local/bin/k3s $* --token-file /etc/ldbench-k3s-token
EOF
}

user_data server --node-label ldbench=coordinator --disable traefik,servicelb,metrics-server,local-storage \
  >"$work/coordinator"
launched=$(launch cluster coordinator 1 "$LDBENCH_AWS_INSTANCE_TYPE" "$LDBENCH_AWS_INSTANCE_PROFILE" "$work/coordinator")
read -r _ ip <<<"$launched"
if [ "$LDBENCH_WORKERS" -gt 0 ]; then
  user_data agent --server "https://$ip:6443" --node-label ldbench=worker >"$work/worker"
  launch cluster worker "$LDBENCH_WORKERS" "$LDBENCH_AWS_INSTANCE_TYPE" "$LDBENCH_AWS_INSTANCE_PROFILE" "$work/worker" \
    >/dev/null
fi
apply_engine
