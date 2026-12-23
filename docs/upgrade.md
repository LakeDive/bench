# Upgrading

An upgrade is the install's first commands again, with the new version. Below, the new release is `v0.3.0`.
The release notes on [GitHub releases](https://github.com/LakeDive/bench/releases) say when a release needs
anything more.

Your profiles, issue template, values and CI/CD variables stay as they are. Results are plain files on the
`results` branch, so an upgrade never touches them.

## 1. Get the new image

```bash
docker pull ghcr.io/lakedive/bench:v0.3.0
```

Air-gapped only: `docker save`, carry the file in, `docker load`, `docker tag` and `docker push`, exactly as in
[install step 1](install.md#1-get-the-image).

## 2. Update

**Kubernetes (Helm):**

```bash
docker run --rm ghcr.io/lakedive/bench:v0.3.0 chart > lakedive-bench.tgz
helm upgrade bench lakedive-bench.tgz -n lakedive -f values.yaml
```

The new chart runs the new image, and its setup step points the GitLab project's `LAKEDIVE_IMAGE` CI/CD variable
at it, so the benchmarks run the new version too. If `values.yaml` sets `image.tag`, change it or remove it.

**Docker Compose:**

```bash
docker run --rm ghcr.io/lakedive/bench:v0.3.0 compose > compose.yaml
docker compose up -d
```

Air-gapped: change `LAKEDIVE_IMAGE` in `.env` to the new tag first.

**GitLab only:** run the same `setup --pages` command as at install, with the new image. Or just change the
`LAKEDIVE_IMAGE` CI/CD variable of the project (Settings → CI/CD → Variables).

**GitHub and Cloudflare:** the workflows name the image. Write them again with the new version into an empty folder,
and copy its `.github` (with `--aws` also `deploy`) over yours (or change the version in the workflows). The version must be newer than v0.3.0:

```bash
docker run --rm -v "$PWD/new:/repo" ghcr.io/lakedive/bench:v0.3.0 \
  init-onprem --provider github --profile trino --host https://trino.internal:8443 --out /repo
```

Then start the **site** workflow once, so the site is the new version too.

## Going back

Run the same commands with the previous version. The old image is still in your registry, and Helm can also go
back by itself: `helm rollback bench -n lakedive`. After a rollback, set the project's `LAKEDIVE_IMAGE` variable
back to the previous image.
