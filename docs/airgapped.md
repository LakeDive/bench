# Air-gapped setup: move the images in

In a network without internet, you bring LakeDive in as files: pull and save on a machine with internet, carry the
files in, load and push them to your private registry. Then follow the [on-prem guide](onprem.md) with your
registry's name. Nothing is built and nothing in the images reaches the internet at run time.

Below, `v0.2.0` is the LakeDive release and `registry.internal/lakedive` is your private registry. Change both.

## What to bring

| file | what is in it |
|---|---|
| `lakedive-v0.2.0-images.tar` | the three images: `runner`, `bench-site`, `mcp` |
| `lakedive-v0.2.0-source.tar.gz` | this repository at the release: the Helm chart (`deploy/helm/lakedive-bench`) and the docs |

## 1. On a machine with internet: pull and save

```bash
VERSION=v0.2.0

for name in runner bench-site mcp; do
  docker pull ghcr.io/lakedive/$name:$VERSION
done

docker save -o lakedive-$VERSION-images.tar \
  ghcr.io/lakedive/runner:$VERSION \
  ghcr.io/lakedive/bench-site:$VERSION \
  ghcr.io/lakedive/mcp:$VERSION

curl -fsSL -o lakedive-$VERSION-source.tar.gz \
  https://github.com/LakeDive/bench/archive/refs/tags/$VERSION.tar.gz

sha256sum lakedive-$VERSION-* > lakedive-$VERSION.sha256
```

Pull with the same CPU architecture as your servers (the images are `linux/amd64`).

## 2. Carry the files in

Copy the two files and `lakedive-v0.2.0.sha256` through your usual transfer process, then check them on the inside:

```bash
sha256sum -c lakedive-v0.2.0.sha256
```

## 3. Inside: load, tag and push to your registry

```bash
VERSION=v0.2.0
REGISTRY=registry.internal/lakedive

docker login registry.internal
docker load -i lakedive-$VERSION-images.tar

for name in runner bench-site mcp; do
  docker tag  ghcr.io/lakedive/$name:$VERSION $REGISTRY/$name:$VERSION
  docker push $REGISTRY/$name:$VERSION
done
```

Podman works the same way (`podman load`, `podman tag`, `podman push`).

## 4. Inside: unpack the Helm chart

Only needed for the site and MCP server on Kubernetes (option B of the on-prem guide). In your internal
repository:

```bash
VERSION=v0.2.0
mkdir -p charts && rm -rf charts/lakedive-bench
tar xzf lakedive-$VERSION-source.tar.gz --strip-components=3 -C charts \
  "bench-${VERSION#v}/deploy/helm/lakedive-bench"
git add charts && git commit -m "LakeDive Helm chart $VERSION"
```

## 5. Continue with the on-prem guide

Follow [onprem.md](onprem.md) from step 1, with `--registry registry.internal/lakedive` in `init-onprem`. Every job
and the Helm values then pull from your registry only.

Two things to know without internet:

- Use TPC-H, TPC-DS, hierarchy or logistics. ClickBench downloads its data from the internet.
- The images trust only public certificate authorities. For Trino or GitLab with an internal CA, set the CI
  variable `LDBENCH_CA_BUNDLE` and the chart's `caBundle` ([onprem.md](onprem.md#5-the-site-and-the-mcp-server)).

## Only if your profiles start their own Trino clusters

Profiles of your existing cluster (`cluster.type: external`, what `init-onprem` writes) need only the three images.
A profile that starts Trino itself (`cluster.type: docker`) also needs these, moved the same way, and the CI
variables that point at your copies:

| image | CI variable for your copy |
|---|---|
| `trinodb/trino:<release>` (each release you compare, e.g. `484`) | `LDBENCH_TRINO_IMAGE_REPO=registry.internal/trinodb/trino` |
| `chrislusf/seaweedfs:4.55` | `LDBENCH_SEAWEEDFS_IMAGE=registry.internal/chrislusf/seaweedfs:4.55` |
| `apache/iceberg-rest-fixture:1.10.1` | `LDBENCH_REST_CATALOG_IMAGE=registry.internal/apache/iceberg-rest-fixture:1.10.1` |
| `openpolicyagent/opa:1.5.1` (access control only) | `LDBENCH_OPA_IMAGE=registry.internal/openpolicyagent/opa:1.5.1` |

Name releases by number (`484`), not `latest`: finding the latest release needs Docker Hub.

## Upgrading

The same three steps with the new version, then one line in your repository: [upgrade.md](upgrade.md).
