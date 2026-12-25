# Example: temporary Trino servers on AWS (EC2 with k3s)

**Not run on AWS yet.** The scripts pass shellcheck, and their logic is tested against a fake `aws` command
(`tests/test_aws_example.py`). An earlier version also launched, found and terminated servers with the real AWS CLI
(version 1) in a local simulator of EC2; k3s, Systems Manager and the engines on such servers were never tried. Read them,
and try them with small servers first. They are a starting point for your own profile, not a supported product.

For every run they launch one coordinator and `workers` worker servers, install k3s, start Trino with the
configuration ldbench rendered (or [DuckDB or DataFusion](#duckdb-and-datafusion)), and terminate the servers at the end. ldbench runs the scripts as a
[command cluster](../../docs/how-to.md#servers-that-your-own-scripts-start).

| script | what it does |
|---|---|
| `deploy.sh`, `restart.sh` | launch the servers and start the engine; start the next configuration's, which can be another engine |
| `teardown.sh`, `verify.sh` | terminate the servers of the deployment; succeed only if AWS lists no server and no disk of it |
| `sweep.sh` | terminate the servers of any run after their expiry; for a schedule |
| `loadgen.sh start`, `loadgen.sh stop` | the small server that runs ldbench |
| `loadgen.sh run` | run a checked request on it and fetch the results (used by the workflow below) |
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

## What the Trino under test can reach

An `image:` target is somebody's program, and it runs on these servers. It shares their network, so it can get the
credentials of their role. With them it can do everything the role can:

- **read every SSM parameter of the account** when the role has the managed policy `AmazonSSMManagedInstanceCore`
  ([it allows](https://docs.aws.amazon.com/aws-managed-policy/latest/reference/AmazonSSMManagedInstanceCore.html)
  `ssm:GetParameter` and `ssm:GetParameters` on `*`). Give the role a copy of that policy without these two. The copy was
  not tried yet, like the rest;
- **change the shared datasets** in the warehouse bucket and the catalog, and with them the results of later runs. After an
  image you do not trust, build them again;
- reach whatever the security group and the subnet allow.

So **use an AWS account that is used for nothing else**. An image also answers the queries that ldbench measures, so it can
make its own run look better than it is. It must not be able to change other runs: that is why the workflow below keeps
results in a bucket of its own.

## DuckDB and DataFusion

Set `workers: 0` in the profile; both run on one server. `LDBENCH_ENGINE` decides what the scripts start: Trino, or the
[service that ldbench renders](../../docs/how-to.md#duckdb-and-datafusion-on-a-server-of-their-own), in a pod with the official
Python image. That image is pinned by digest for each version of Python that ldbench runs on; the version must be the one on
the load generator. The scripts remove one engine, and wait until its pods are gone, before they start the next.

- **The service listens on the server's private address, port 8080.** The connection is not encrypted. The security group
  must let nothing else in, as described below.
- **Its token** is in a Kubernetes Secret on the server, and in the command that Systems Manager keeps in its history. Who may
  read that history can read it. It is random for each start, and useless outside the security group.
- **Keys.** Set `LDBENCH_S3_ENGINE_CREDENTIALS=chain`. The service gets the keys of the server's role from the metadata service and renews
  them. A statement that runs while they expire fails, see the page above.
- **Memory.** The pod gets 2 GB more than `resources.memory`, for the service itself. What an engine spills goes to the
  server's disk (`LDBENCH_AWS_DISK_GB`, 100 by default).

**This part has not been run on AWS either.** The pod's command, user and read-only file system were tried in a Docker
container, not in k3s. The size of the command for Systems Manager (about 35 KB) was not tried.

## What you prepare once

- A private subnet with a NAT gateway (the servers download k3s and images) and, for S3, a gateway endpoint. No server
  gets a public address.
- A security group that allows all traffic between its own members and nothing else from outside.
- An instance profile for the Trino servers: the narrower copy of `AmazonSSMManagedInstanceCore` from above, and read and
  write access to the warehouse and raw buckets, to no other bucket.
- An instance profile for the load generator: the same policy, the same buckets, `iam:PassRole` for the
  first profile, `ssm:GetParameters` for the public Amazon Linux image parameter, `ssm:SendCommand`,
  `ssm:GetCommandInvocation`, `ssm:DescribeInstanceInformation`, `ec2:RunInstances`, `ec2:CreateTags`,
  `ec2:DescribeInstances`, `ec2:DescribeVolumes` and `ec2:TerminateInstances`. Limit the last one to resources that
  have the tag `ldbench:run-id`.
- An Iceberg REST catalog that the subnet can reach.

There are no access keys: both kinds of servers use the short-lived credentials of their role, and `deploy.sh` stops
if a catalog file of Trino contains a key. Commands reach the servers through Systems Manager, so there is no SSH.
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
echo "$LDBENCH_EXPIRES_AT"
deploy/aws-ec2-k3s/loadgen.sh start          # prints the server's id and private address
aws ssm start-session --region "$LDBENCH_AWS_REGION" --target i-...
```

`start` waits up to ten minutes for servers of another run to go, and then refuses: there is one set of servers at a time.

On the load generator, in a checkout of this repository with `uv` installed:

```bash
export LDBENCH_AWS_REGION=eu-west-1 LDBENCH_AWS_SUBNET=subnet-... LDBENCH_AWS_SECURITY_GROUP=sg-...
export LDBENCH_AWS_INSTANCE_PROFILE=ldbench-trino LDBENCH_AWS_INSTANCE_TYPE=r6i.2xlarge
export LDBENCH_STACK=external LDBENCH_S3_REGION=eu-west-1 LDBENCH_CATALOG_URI=http://catalog.example.com:8181
export LDBENCH_WAREHOUSE_BUCKET=acme-bench-warehouse LDBENCH_RAW_BUCKET=acme-bench-raw
export LDBENCH_RUN_ID=trial-... LDBENCH_EXPIRES_AT=...   # the same id and end
uv run ldbench compare 482 484 -b tpch --sf 100 --memory 48g --build-dataset \
  --cluster deploy/aws-ec2-k3s/profile.yaml
```

Run it inside `tmux` (`sudo dnf install -y tmux`) or with `systemd-run`: Systems Manager ends an idle session after
20 minutes by default, and a closed session stops the run and removes its servers.

Then `loadgen.sh stop`, with the same `LDBENCH_RUN_ID`. The scripts need a Linux shell, version 2 of the AWS CLI and
x86-64 servers.

## Started from the request form of a private GitHub install

**Never run on GitHub and AWS together.** The workflow is a template; its steps are tested with stand-ins only
(`tests/test_private_cloud.py`). `lakedive-bench init-onprem --provider github --aws` writes it into your private repository,
with these scripts and a cluster profile ([install](../../docs/install.md#temporary-servers-on-aws)). For a request:

1. **check** has no AWS credentials. It refuses a request unless its profile uses exactly these scripts and stays
   within the limits at the top of that job: workers and hours. Pull requests and branches are refused: no code is built here.
2. **run** gets short-lived credentials, starts the load generator, runs the request there and waits. Runs wait for each
   other, up to 100 of them, and a run does not start while servers of another one are there. No server gets
   a later end than the run, also when each configuration gets new servers.
3. **teardown** runs on another machine, also after a failure or a cancelled run. It terminates everything with the
   run id, the load generator first, checks that nothing is left and tries three times.
4. **cloud-sweep** runs `sweep.sh` every hour.

**Everybody with write access to the repository can start these servers, without a second person and as often as they
like.** The workflow limits one run, not the number of runs. Only what you allow in IAM limits the cost; a budget alarm tells you about it.

The run id is `gh-<repository id>-<workflow run id>-<attempt>`. Nobody can choose it, so a teardown cannot hit the servers
of somebody else.

### Roles

Add GitHub as an [OpenID Connect provider](https://docs.github.com/en/actions/how-tos/secure-your-work/security-harden-deployments/oidc-in-aws)
to the AWS account. No key is stored in GitHub. Both roles trust only the default branch of your repository, so who can change
that branch can use the roles for anything they allow. Protect it. For a private repository of an organization, limiting
[who can push](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches)
needs GitHub Team or Enterprise. Where the branch cannot be protected, every person with write access has both roles.

```json
{"Version": "2012-10-17", "Statement": [{
  "Effect": "Allow", "Action": "sts:AssumeRoleWithWebIdentity",
  "Principal": {"Federated": "arn:aws:iam::111122223333:oidc-provider/token.actions.githubusercontent.com"},
  "Condition": {"StringEquals": {
    "token.actions.githubusercontent.com:aud": "sts.amazonaws.com",
    "token.actions.githubusercontent.com:sub": "repo:acme/bench:ref:refs/heads/main",
    "token.actions.githubusercontent.com:repository_id": "1296269",
    "token.actions.githubusercontent.com:job_workflow_ref": "acme/bench/.github/workflows/benchmark.yml@refs/heads/main"}}}]}
```

GitHub documents `job_workflow_ref` for reusable workflows, which is how the request form starts this one. Check on a first
run that AWS also accepts it for **Run workflow**. Without that line, every workflow on the branch can use the role.

Repositories created since July 15, 2026 have their ids in `sub`: `repo:acme@123456/bench@1296269:ref:refs/heads/main`.

| variable | role | permissions |
|---|---|---|
| `LDBENCH_AWS_ROLE` | trust as above, maximum session of 6 hours | `ec2:RunInstances` for the type of the load generator only (`ec2:InstanceType`), `ec2:CreateTags` while launching (`ec2:CreateAction`), `ec2:DescribeInstances`; `iam:PassRole` for the load generator's role only; `ssm:GetParameters`, `ssm:DescribeInstanceInformation`, `ssm:GetCommandInvocation`, and `ssm:SendCommand` only for `AWS-RunShellScript` on servers with the tag `ldbench:role` = `loadgen`; `s3:ListBucket` on the results bucket and `s3:GetObject` on `ldbench-runs/*` in it |
| `LDBENCH_AWS_CLEANUP_ROLE` | trust without the `job_workflow_ref` line, because two workflows use it | `ec2:DescribeInstances`, `ec2:DescribeVolumes`, and `ec2:TerminateInstances` only for servers with the tag `ldbench:run-id` |

The workflow limits workers and hours. **Limit the server types in IAM as well**, with `ec2:InstanceType` in the role of
the load generator, and set a budget alarm. With a type other than `r6i.2xlarge`, change `memory` in the profile too.

`LDBENCH_RESULTS_BUCKET` is a bucket for nothing but the results on their way to GitHub. The load generator needs
`s3:PutObject` for `ldbench-runs/*` in it. **The role of the Trino servers must have no access to it**, or an image could
replace the results of a run. The script refuses the warehouse and the raw bucket, but it cannot see your policies. Delete
the files after some days with a lifecycle rule. A run that is on the `results` branch already is never replaced.

To let a second person approve each run, add a GitHub environment with
[required reviewers](https://docs.github.com/en/actions/reference/workflows-and-actions/deployments-and-environments) to the job
**run** (`environment: ...`). In a private repository that needs GitHub Enterprise: with Free, Pro and Team, GitHub offers
required reviewers only for public repositories. `sub` is then `repo:acme/bench:environment:<name>`, and the policy needs
`"token.actions.githubusercontent.com:ref": "refs/heads/main"` instead.
