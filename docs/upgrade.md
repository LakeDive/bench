# Upgrading an on-prem install

An upgrade changes two things in your internal repository, and nothing else:

1. **The version** in `.gitlab-ci.yml` and `values-internal.yaml` (the images).
2. **The Helm chart folder** `charts/lakedive-bench`, only if you run the site and MCP server on Kubernetes.

Your profiles, issue template, values and CI variables stay as they are. The release notes on
[GitHub releases](https://github.com/LakeDive/bench/releases) say when a release needs anything more.

Below, the new release is `v0.3.0`.

## With internet (or a pull-through mirror)

**1. Images: change the version.**

In `.gitlab-ci.yml`:

```yaml
variables:
  LAKEDIVE_VERSION: "v0.3.0"
```

In `values-internal.yaml` (Kubernetes only): `mcp.image.tag: v0.3.0`, and the `FROM` line of your site image.

**2. Chart (Kubernetes only): replace the folder.**

```bash
VERSION=v0.3.0
rm -rf charts/lakedive-bench
curl -fsSL https://github.com/LakeDive/bench/archive/refs/tags/$VERSION.tar.gz \
  | tar xz --strip-components=3 -C charts "bench-${VERSION#v}/deploy/helm/lakedive-bench"
git diff --stat charts/                      # what changed in the chart
```

**3. Commit, push and deploy.**

```bash
git add .gitlab-ci.yml values-internal.yaml charts
git commit -m "LakeDive $VERSION" && git push
helm upgrade lakedive-bench charts/lakedive-bench -n lakedive -f values-internal.yaml
```

The next scheduled pipeline runs the new version.

## Air-gapped

**1. Outside: build the bundle** of the new version, exactly as in [airgapped.md](airgapped.md#1-on-a-machine-with-internet-pull-and-save)
(`VERSION=v0.3.0`): the images file and the source file.

**2. Inside: push the images** as in [airgapped.md step 3](airgapped.md#3-inside-load-tag-and-push-to-your-registry).

**3. Inside: replace the chart** from the source file (Kubernetes only):

```bash
VERSION=v0.3.0
rm -rf charts/lakedive-bench
tar xzf lakedive-$VERSION-source.tar.gz --strip-components=3 -C charts \
  "bench-${VERSION#v}/deploy/helm/lakedive-bench"
```

**4. Change the version, commit, deploy:** the same as steps 1 and 3 of the section above.

## Going back

Set the previous version again (and restore the previous chart folder with `git checkout <commit> -- charts`), push,
and run `helm upgrade` again. The old images are still in your registry. Results are plain files on the `results`
branch, so they are not touched by an upgrade or a rollback.
