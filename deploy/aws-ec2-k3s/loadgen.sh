#!/usr/bin/env bash
# loadgen.sh start|stop: the small server that runs ldbench, next to the Trino servers but never on one of them.
# loadgen.sh run REQUEST_JSON OUT_DIR: run a checked request on it and wait for the results. From the directory that
# has profiles/ and deploy/aws-ec2-k3s/ (a private GitHub install; templates/github-aws.yml).
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
check_run_id
LDBENCH_DEPLOYMENT_ID='' # it belongs to the run, not to one deployment
AWS_CLI=public.ecr.aws/aws-cli/aws-cli:2.44.7

s3() { aws --region "$LDBENCH_AWS_REGION" --output text s3 "$@"; }

# Runs that have servers now, except this one. Callers must use x=$(other_runs), as for servers().
other_runs() {
  local found
  found=$(ec2 describe-instances --filters "Name=tag-key,Values=ldbench:run-id" \
    "Name=instance-state-name,Values=pending,running,stopping,stopped" \
    --query "Reservations[].Instances[].[Tags[?Key=='ldbench:run-id'].Value|[0]]") || return
  grep -vxF -- "$LDBENCH_RUN_ID" <<<"$found" | sort -u || true
}

# One set of servers at a time. The teardown of the run before may still be going, so wait for it a little.
wait_for_others() {
  local found
  for _ in $(seq 20); do
    found=$(other_runs)
    [ -n "$found" ] || return 0
    echo "waiting for the servers of ${found//$'\n'/ } to go" >&2
    sleep 30
  done
  die "there are still servers of ${found//$'\n'/ }: remove them first (teardown.sh, loadgen.sh stop)"
}

run() {
  local request=$1 out=$2 name id found code size dest
  need LDBENCH_EXPIRES_AT LAKEDIVE_IMAGE LDBENCH_RESULTS_BUCKET
  [[ "$LAKEDIVE_IMAGE" =~ ^[A-Za-z0-9][A-Za-z0-9._/:@-]*$ ]] || die "bad LAKEDIVE_IMAGE"
  [[ "$LDBENCH_RESULTS_BUCKET" =~ ^[a-z0-9][a-z0-9.-]*$ ]] || die "bad LDBENCH_RESULTS_BUCKET"
  # The Trino under test can use the role of its servers, which writes to those two buckets.
  [[ "$LDBENCH_RESULTS_BUCKET" != "${LDBENCH_RAW_BUCKET:-}" && "$LDBENCH_RESULTS_BUCKET" != "${LDBENCH_WAREHOUSE_BUCKET:-}" ]] ||
    die "LDBENCH_RESULTS_BUCKET must be a bucket of its own: Trino could change the results"
  [[ "$LDBENCH_AWS_REGION" =~ ^[a-z0-9-]+$ ]] || die "bad LDBENCH_AWS_REGION"
  dest=s3://$LDBENCH_RESULTS_BUCKET/ldbench-runs/$LDBENCH_RUN_ID
  id=$(servers loadgen)
  [[ -n "$id" && "$id" != *[[:space:]]* ]] || die "run $LDBENCH_RUN_ID needs exactly one load generator, not '$id'"
  found=$(aws --region "$LDBENCH_AWS_REGION" --output text s3api list-objects-v2 --bucket "$LDBENCH_RESULTS_BUCKET" \
    --prefix "ldbench-runs/$LDBENCH_RUN_ID/" --max-keys 1 --query KeyCount)
  [ "$found" = 0 ] || die "$dest has results already: every run needs an LDBENCH_RUN_ID of its own"

  # The request and the settings travel as files. Nothing of them is part of a command.
  mkdir "$work/job"
  cp "$request" "$work/job/request.json"
  for name in LDBENCH_RUN_ID LDBENCH_EXPIRES_AT LDBENCH_AWS_REGION LDBENCH_AWS_SUBNET LDBENCH_AWS_SECURITY_GROUP \
    LDBENCH_AWS_INSTANCE_PROFILE LDBENCH_AWS_INSTANCE_TYPE LDBENCH_AWS_DISK_GB LDBENCH_STACK LDBENCH_S3_REGION \
    LDBENCH_S3_ENGINE_CREDENTIALS LDBENCH_CATALOG_URI LDBENCH_WAREHOUSE_BUCKET LDBENCH_RAW_BUCKET; do
    [[ "${!name:-}" != *$'\n'* ]] || die "bad $name"
    [ -z "${!name:-}" ] || echo "$name=${!name}"
  done >"$work/job/env"
  # builds of pull requests and branches do not run next to the server's role
  printf '%s\n' LDBENCH_NO_BUILDS=1 LDBENCH_OWN_PROFILES=1 LDBENCH_PROFILES_DIR=profiles \
    GITHUB_OUTPUT=/ldbench/out/output >>"$work/job/env"
  printf 'FROM %s AS aws\nFROM %s\nCOPY --from=aws /usr/local/aws-cli /usr/local/aws-cli\nRUN %s\n' \
    "$AWS_CLI" "$LAKEDIVE_IMAGE" \
    "ln -s /usr/local/aws-cli/v2/current/bin/aws /usr/local/bin/aws && aws --version" >"$work/job/Dockerfile"
  cat >"$work/job/run.sh" <<EOF
#!/bin/bash
cd /ldbench
s3() { docker run --rm -i --network host -v /ldbench/out:/out:ro --entrypoint aws ldbench-run --region $LDBENCH_AWS_REGION s3 "\$@"; }
docker run --rm --network host --env-file env -v /ldbench:/ldbench -w /ldbench ldbench-run \\
  request run request.json -o out/results >out/log 2>&1
code=\$?
for _ in 1 2 3; do
  s3 cp --recursive --no-follow-symlinks --only-show-errors /out $dest/out && break
  sleep 20
done || code=1
echo "\$code" | s3 cp - $dest/exit-code # last: it says that the rest is complete
EOF
  tar -czf "$work/job.tar.gz" -C "$work/job" request.json env Dockerfile run.sh -C "$PWD" profiles deploy/aws-ec2-k3s
  cat >"$work/setup.sh" <<EOF
set -euo pipefail
cloud-init status --wait >/dev/null || true # until docker is installed
docker info >/dev/null
mkdir /ldbench /ldbench/out
base64 -d <<'JOB' | tar -xz --no-same-owner -C /ldbench
$(base64 "$work/job.tar.gz")
JOB
docker build -q -t ldbench-run - </ldbench/Dockerfile
systemd-run --unit=ldbench-run --collect bash /ldbench/run.sh
EOF
  size=$(stat -c %s "$work/setup.sh")
  [ "$size" -le 40000 ] || die "profiles/ and the request are too large to send ($size bytes)"
  on_server "$id" "$work/setup.sh"

  echo "ldbench runs on $id until $LDBENCH_EXPIRES_AT at the latest"
  until code=$(s3 cp "$dest/exit-code" - 2>/dev/null); do
    minutes_left >/dev/null
    sleep 30
    found=$(servers loadgen) || continue # AWS did not answer: ask again
    [ -n "$found" ] || die "the load generator is gone"
  done
  mkdir -p "$out"
  s3 cp --recursive --only-show-errors "$dest/out" "$out"
  [[ "$code" =~ ^[0-9]{1,3}$ && "$code" -le 255 ]] || die "bad exit code"
  echo "ldbench ended with exit code $code"
  return "$code"
}

case "${1:-}" in
start)
  need LDBENCH_EXPIRES_AT LDBENCH_AWS_SUBNET LDBENCH_AWS_SECURITY_GROUP LDBENCH_AWS_LOADGEN_PROFILE
  minutes_left >/dev/null
  wait_for_others
  minutes=$(minutes_left)
  cat >"$work/data" <<EOF
#!/bin/bash
shutdown -P +$minutes
dnf install -y git docker && systemctl enable --now docker
EOF
  launch loadgen loadgen 1 "${LDBENCH_AWS_LOADGEN_TYPE:-c6i.xlarge}" "$LDBENCH_AWS_LOADGEN_PROFILE" "$work/data"
  ;;
run)
  [ $# -eq 3 ] || die "usage: loadgen.sh run REQUEST_JSON OUT_DIR"
  run "$2" "$3"
  ;;
stop) terminate loadgen ;;
*) die "usage: loadgen.sh start|run|stop" ;;
esac
