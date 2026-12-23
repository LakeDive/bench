# shellcheck shell=bash
# Shared by the scripts of this folder. An example that has NOT been run on AWS: read README.md first.
set -euo pipefail
export AWS_PAGER=""
umask 077 # the user data in $work holds the k3s token, which lives as long as the servers
work=$(mktemp -d) # the only one, so that the trap removes everything
trap 'rm -rf "$work"' EXIT

AMI="resolve:ssm:/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64"

die() {
  echo "error: $*" >&2
  exit 1
}

need() {
  local name
  for name in "$@"; do
    [ -n "${!name:-}" ] || die "$name is not set"
  done
}

need LDBENCH_AWS_REGION
# the scripts must act on the servers of one run only, so its ids are checked before they get into any filter
check_run_id() {
  need LDBENCH_RUN_ID
  [[ "$LDBENCH_RUN_ID" =~ ^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$ ]] || die "bad LDBENCH_RUN_ID"
  [[ "${LDBENCH_DEPLOYMENT_ID:-}" =~ ^[a-z0-9]*$ ]] || die "bad LDBENCH_DEPLOYMENT_ID"
}

# Sets `mine`, the filters for what belongs to this deployment. Two runs can have the same run id by mistake, so
# ldbench gives every deployment an id of its own. Without it (a script started by hand): everything of the run.
filter_mine() {
  mine=("Name=tag:ldbench:run-id,Values=$LDBENCH_RUN_ID")
  [ -z "${LDBENCH_DEPLOYMENT_ID:-}" ] || mine+=("Name=tag:ldbench:deployment,Values=$LDBENCH_DEPLOYMENT_ID")
}

# The same in words: a message about one deployment must not read as if it were about the whole run.
whose() { echo "${LDBENCH_DEPLOYMENT_ID:+deployment $LDBENCH_DEPLOYMENT_ID of }run $LDBENCH_RUN_ID"; }

ec2() { aws --region "$LDBENCH_AWS_REGION" --output text ec2 "$@"; }
ssm() { aws --region "$LDBENCH_AWS_REGION" --output text ssm "$@"; }

# Seconds since 1970 of an LDBENCH_EXPIRES_AT value; fails when it is not one.
epoch() {
  [[ "$1" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$ ]] && date -u -d "$1" +%s 2>/dev/null
}

minutes_left() {
  need LDBENCH_EXPIRES_AT
  local end left
  end=$(epoch "$LDBENCH_EXPIRES_AT") || die "bad LDBENCH_EXPIRES_AT"
  left=$(((end - $(date +%s)) / 60))
  [ "$left" -ge 5 ] || die "less than 5 minutes until LDBENCH_EXPIRES_AT"
  echo "$left"
}

# servers ROLE [QUERY]: what this deployment has of a role (cluster, loadgen) and is not gone yet. Callers must use
# x=$(servers ...) so that a failed AWS call ends the script: no answer does not mean no servers.
servers() {
  local mine
  filter_mine
  ec2 describe-instances \
    --filters "${mine[@]}" "Name=tag:ldbench:role,Values=$1" \
    "Name=instance-state-name,Values=pending,running,shutting-down,stopping,stopped" \
    --query "${2:-Reservations[].Instances[].[InstanceId]}"
}

# launch ROLE NODE COUNT TYPE INSTANCE_PROFILE USER_DATA_FILE: prints "id private-ip" per server. The server's own
# shutdown timer (first thing in the user data) terminates it, with its disk, when nobody else does.
launch() {
  local tags="Tags=[{Key=ldbench:run-id,Value=$LDBENCH_RUN_ID},{Key=ldbench:expires-at,Value=$LDBENCH_EXPIRES_AT}"
  tags="$tags,{Key=ldbench:role,Value=$1},{Key=ldbench:node,Value=$2},{Key=Name,Value=$LDBENCH_RUN_ID-$2}"
  [ -z "${LDBENCH_DEPLOYMENT_ID:-}" ] || tags="$tags,{Key=ldbench:deployment,Value=$LDBENCH_DEPLOYMENT_ID}"
  tags="$tags]"
  ec2 run-instances --image-id "$AMI" --count "$3" --instance-type "$4" \
    --iam-instance-profile "Name=$5" --user-data "file://$6" \
    --instance-initiated-shutdown-behavior terminate \
    --subnet-id "$LDBENCH_AWS_SUBNET" --security-group-ids "$LDBENCH_AWS_SECURITY_GROUP" \
    --no-associate-public-ip-address \
    --metadata-options "HttpTokens=required,HttpPutResponseHopLimit=1" \
    --block-device-mappings \
    "DeviceName=/dev/xvda,Ebs={VolumeSize=${LDBENCH_AWS_DISK_GB:-100},VolumeType=gp3,Encrypted=true,DeleteOnTermination=true}" \
    --tag-specifications "ResourceType=instance,$tags" "ResourceType=volume,$tags" \
    --query "Instances[].[InstanceId,PrivateIpAddress]"
}

# terminate ROLE: every server of the role, and wait until they are gone. Succeeds when there are none.
terminate() {
  local found ids
  found=$(servers "$1")
  read -ra ids <<<"${found//$'\n'/ }"
  if [ "${#ids[@]}" -eq 0 ]; then
    echo "$(whose) has no $1 servers"
    return
  fi
  echo "terminating ${ids[*]}"
  ec2 terminate-instances --instance-ids "${ids[@]}" >/dev/null
  ec2 wait instance-terminated --instance-ids "${ids[@]}"
}

# on_server INSTANCE_ID SCRIPT_FILE: run a script as root over Systems Manager (no SSH, no open port).
on_server() {
  local command status params
  params=$work/params.json
  printf '{"commands":["echo %s | base64 -d | bash"]}' "$(base64 -w0 "$2")" >"$params"
  for _ in $(seq 60); do # a new server registers itself after booting
    status=$(ssm describe-instance-information --filters "Key=InstanceIds,Values=$1" \
      --query "InstanceInformationList[].PingStatus")
    [ "$status" = Online ] && break
    sleep 5
  done
  [ "$status" = Online ] || die "server $1 did not register with Systems Manager"
  command=$(ssm send-command --instance-ids "$1" --document-name AWS-RunShellScript \
    --parameters "file://$params" --query Command.CommandId)
  for _ in $(seq 720); do # Systems Manager stops the script after an hour
    sleep 5
    # right after sending, the invocation may not be known yet
    status=$(ssm get-command-invocation --command-id "$command" --instance-id "$1" --query Status 2>/dev/null) ||
      status=Pending
    case "$status" in
    Success) return ;;
    Pending | InProgress | Delayed) ;;
    *)
      ssm get-command-invocation --command-id "$command" --instance-id "$1" \
        --query "[StandardOutputContent,StandardErrorContent]" >&2 || true
      die "the setup on server $1 ended with $status"
      ;;
    esac
  done
  die "the setup on server $1 did not end"
}

# Trino with the configuration ldbench rendered, on the k3s cluster of this run. For the first configuration and,
# after a restart, for the next ones.
apply_trino() {
  need LDBENCH_IMAGE LDBENCH_WORKERS LDBENCH_MEMORY LDBENCH_CONFIG_DIR
  local dir=$LDBENCH_CONFIG_DIR found id ip memory limits files unit=Gi
  # these values end up in a manifest and a script
  [[ "$LDBENCH_IMAGE" =~ ^[A-Za-z0-9][A-Za-z0-9._/:@-]*$ ]] || die "bad LDBENCH_IMAGE"
  [[ "$LDBENCH_WORKERS" =~ ^[0-9]+$ ]] || die "bad LDBENCH_WORKERS"
  [[ "$LDBENCH_MEMORY" =~ ^([0-9]+)([gGmM])[bB]?$ ]] || die "LDBENCH_MEMORY must look like 24g"
  memory=${BASH_REMATCH[1]}
  [[ "${BASH_REMATCH[2]}" == [mM] ]] && unit=Mi
  limits="memory: $memory$unit"
  if [ -n "${LDBENCH_CPUS:-}" ]; then
    [[ "$LDBENCH_CPUS" =~ ^[0-9]+(\.[0-9]+)?$ ]] || die "bad LDBENCH_CPUS"
    limits="$limits, cpu: \"$LDBENCH_CPUS\""
  fi
  if grep -rqE '^(hive\.)?s3\.aws-(access|secret)-key' "$dir/catalog"; then
    die "the catalogs contain an S3 key: set LDBENCH_S3_ENGINE_CREDENTIALS=chain, the servers have a role"
  fi

  found=$(servers cluster \
    "Reservations[].Instances[?Tags[?Key=='ldbench:node' && Value=='coordinator']][].[InstanceId,PrivateIpAddress]")
  read -r id ip <<<"$found"
  [ -n "${ip:-}" ] || die "$(whose) has no coordinator server"
  [[ "$found" != *$'\n'* ]] || die "$(whose) has several coordinator servers: two runs use the same id"

  {
    trino_manifest coordinator Deployment "$limits"
    [ "$LDBENCH_WORKERS" -eq 0 ] || trino_manifest worker DaemonSet "$limits"
  } >"$work/trino.yaml"
  cp "$work/trino.yaml" "$dir/deployment.yaml" # ldbench stores it with the result
  files=(config.properties jvm.config catalog)
  [ "$LDBENCH_WORKERS" -eq 0 ] || files+=(worker-config.properties)
  tar -C "$dir" -cf "$work/config.tar" "${files[@]}"
  tar -C "$work" -rf "$work/config.tar" trino.yaml
  cat >"$work/setup.sh" <<EOF
set -euo pipefail
export KUBECONFIG=/etc/rancher/k3s/k3s.yaml
kubectl() { /usr/local/bin/k3s kubectl "\$@"; }
dir=\$(mktemp -d)
base64 -d <<'CONFIG' | tar -xz -C "\$dir"
$(gzip -c "$work/config.tar" | base64)
CONFIG
cd "\$dir"
for _ in \$(seq 120); do
  ready=\$(kubectl get nodes --no-headers 2>/dev/null | grep -cw Ready || true)
  [ "\${ready:-0}" -ge $((LDBENCH_WORKERS + 1)) ] && break
  sleep 5
done
[ "\${ready:-0}" -ge $((LDBENCH_WORKERS + 1)) ] || { echo "only \${ready:-0} nodes are ready" >&2; exit 1; }
config() { kubectl create configmap "\$@" --dry-run=client -o yaml | kubectl apply -f -; }
config coordinator --from-file=config.properties --from-file=jvm.config
[ ! -e worker-config.properties ] ||
  config worker --from-file=config.properties=worker-config.properties --from-file=jvm.config
config catalog --from-file=catalog
kubectl apply -f trino.yaml
kubectl rollout status deployment/trino-coordinator --timeout=900s
[ ! -e worker-config.properties ] || kubectl rollout status daemonset/trino-worker --timeout=900s
EOF
  on_server "$id" "$work/setup.sh"
  echo "http://$ip:8080" >"$dir/coordinator-url"
}

# The pods use the servers' network: ldbench reaches the coordinator inside the subnet, and Trino gets the
# servers' role from the metadata service. The annotation replaces the pods also when only the configuration changed.
trino_manifest() {
  local node=$1 kind=$2 limits=$3
  cat <<EOF
apiVersion: apps/v1
kind: $kind
metadata: {name: trino-$node}
spec:
  $([ "$kind" = Deployment ] && echo "strategy: {type: Recreate}" ||
    echo "updateStrategy: {type: RollingUpdate, rollingUpdate: {maxUnavailable: 100%}}")
  selector: {matchLabels: {app: trino-$node}}
  template:
    metadata:
      labels: {app: trino-$node}
      annotations: {ldbench/started: "$(date -u +%Y-%m-%dT%H:%M:%S.%NZ)"}
    spec:
      hostNetwork: true
      dnsPolicy: ClusterFirstWithHostNet
      nodeSelector: {ldbench: $node}
      automountServiceAccountToken: false
      containers:
        - name: trino
          image: "$LDBENCH_IMAGE"
          resources: {limits: {$limits}}
          readinessProbe: {httpGet: {path: /v1/info, port: 8080}, periodSeconds: 5}
          volumeMounts:
            - {name: config, mountPath: /etc/trino/config.properties, subPath: config.properties}
            - {name: config, mountPath: /etc/trino/jvm.config, subPath: jvm.config}
            - {name: catalog, mountPath: /etc/trino/catalog}
      volumes:
        - {name: config, configMap: {name: $node}}
        - {name: catalog, configMap: {name: catalog}}
---
EOF
  [ "$node" = worker ] || cat <<EOF
apiVersion: v1
kind: Service
metadata: {name: ldbench-trino} # the name in the workers' discovery.uri
spec:
  clusterIP: None
  selector: {app: trino-coordinator}
---
EOF
}
