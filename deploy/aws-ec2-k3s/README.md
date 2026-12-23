# Example: temporary Trino servers on AWS (EC2 with k3s)

**Not run on AWS yet.** The scripts pass shellcheck, and their logic is tested against a fake `aws` command
(`tests/test_aws_example.py`). An earlier version also launched, found and terminated servers with the real AWS CLI
(version 1) in a local simulator of EC2; k3s, Systems Manager and Trino on such servers were never tried. Read them,
and try them with small servers first. They are a starting point for your own profile, not a supported product.

For every run they launch one coordinator and `workers` worker servers, install k3s, start Trino with the
configuration ldbench rendered, and terminate the servers at the end. ldbench runs the scripts as a
[command cluster](../../docs/how-to.md#servers-that-your-own-scripts-start).

| script | what it does |
|---|---|
| `deploy.sh`, `restart.sh` | launch the servers and start Trino; start Trino again for the next configuration |
| `teardown.sh`, `verify.sh` | terminate the servers of the deployment; succeed only if AWS lists no server and no disk of it |
| `sweep.sh` | terminate the servers of any run after their expiry; for a schedule |
| `loadgen.sh start`, `loadgen.sh stop` | the small server that runs ldbench |
| `profile.yaml` | template of the cluster profile |

## What keeps servers from staying

1. ldbench runs the teardown when a run ends, fails or is interrupted, retries it and checks it. After ldbench was
   killed, `ldbench request cleanup` on the load generator does it, for a profile in `LDBENCH_PROFILES_DIR`. Run it with
   the same `LDBENCH_AWS_REGION`: in another region AWS lists no servers, and that looks like success.
2. Every server shuts itself down at `LDBENCH_EXPIRES_AT`, and a shutdown terminates it together with its disk. This
   also works when the load generator is gone.
3. `sweep.sh`, on a schedule somewhere else, terminates servers whose `ldbench:expires-at` tag has passed. It leaves
   servers alone whose tag it cannot read, and fails for those and for servers it cannot terminate, so that somebody
   looks.

All servers and disks carry the tags `ldbench:run-id`, `ldbench:expires-at` and `ldbench:role`, and those of Trino also
`ldbench:deployment`. The teardown that ldbench runs removes only its own deployment, also when two runs have the same
run id. Started by hand, without `LDBENCH_DEPLOYMENT_ID`, `teardown.sh` removes all Trino servers of the run id.

## What you prepare once

- A private subnet with a NAT gateway (the servers download k3s and images) and, for S3, a gateway endpoint. No server
  gets a public address.
- A security group that allows all traffic between its own members and nothing else from outside.
- An instance profile for the Trino servers: `AmazonSSMManagedInstanceCore`, and read and write access to the
  warehouse and raw buckets.
- An instance profile for the load generator: `AmazonSSMManagedInstanceCore`, the same buckets, `iam:PassRole` for the
  first profile, `ssm:GetParameters` for the public Amazon Linux image parameter, `ssm:SendCommand`,
  `ssm:GetCommandInvocation`, `ssm:DescribeInstanceInformation`, `ec2:RunInstances`, `ec2:CreateTags`,
  `ec2:DescribeInstances`, `ec2:DescribeVolumes` and `ec2:TerminateInstances`. Limit the last one to resources that
  have the tag `ldbench:run-id`.
- An Iceberg REST catalog that the subnet can reach.

There are no access keys: both kinds of servers use the short-lived credentials of their role, and `deploy.sh` stops
if a catalog file contains a key. Commands reach the servers through Systems Manager, so there is no SSH.
The k3s token of a run is part of the servers' user data. Who may read user data in the account can read it; it is
random for each run and useless outside the security group.

## A run

From a machine with short-lived credentials (`aws sso login`, or OpenID Connect in CI):

```bash
export LDBENCH_AWS_REGION=eu-west-1 LDBENCH_AWS_SUBNET=subnet-... LDBENCH_AWS_SECURITY_GROUP=sg-...
export LDBENCH_AWS_LOADGEN_PROFILE=ldbench-loadgen
export LDBENCH_RUN_ID=trial-$(date +%s)-$RANDOM   # one run only: a second one is refused
echo "$LDBENCH_RUN_ID"
export LDBENCH_EXPIRES_AT=$(date -u -d '+6 hours' +%Y-%m-%dT%H:%M:%SZ)
deploy/aws-ec2-k3s/loadgen.sh start          # prints the server's id and private address
aws ssm start-session --region "$LDBENCH_AWS_REGION" --target i-...
```

On the load generator, in a checkout of this repository with `uv` installed:

```bash
export LDBENCH_AWS_REGION=eu-west-1 LDBENCH_AWS_SUBNET=subnet-... LDBENCH_AWS_SECURITY_GROUP=sg-...
export LDBENCH_AWS_INSTANCE_PROFILE=ldbench-trino LDBENCH_AWS_INSTANCE_TYPE=r6i.2xlarge
export LDBENCH_STACK=external LDBENCH_S3_REGION=eu-west-1 LDBENCH_CATALOG_URI=http://catalog.example.com:8181
export LDBENCH_WAREHOUSE_BUCKET=acme-bench-warehouse LDBENCH_RAW_BUCKET=acme-bench-raw
export LDBENCH_RUN_ID=trial-...   # the same id
uv run ldbench compare 482 484 -b tpch --sf 100 --memory 48g --build-dataset \
  --cluster deploy/aws-ec2-k3s/profile.yaml
```

Run it inside `tmux` (`sudo dnf install -y tmux`) or with `systemd-run`: Systems Manager ends an idle session after
20 minutes by default, and a closed session stops the run and removes its servers.

Then `loadgen.sh stop`, with the same `LDBENCH_RUN_ID`. The scripts need a Linux shell, version 2 of the AWS CLI and
x86-64 servers.
