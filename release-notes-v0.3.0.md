LakeDive Bench 0.3.0 makes installing LakeDive in your own network a few commands, and turns the docs into real docs pages.

## Highlights

- **One image** (#92). `ghcr.io/lakedive/bench:v0.3.0` holds the benchmark runner, the site, the MCP server for AI agents, the Helm chart and a Docker Compose file. Air-gapped installs move just this one image: `docker save`, `docker load`, `docker push`.
- **Install with Helm, and the GitLab project is prepared for you** (#92). `helm install` creates the GitLab project if it is missing, adds the CI file, the issue template, a first cluster profile, the labels, the CI/CD variables and the pipeline schedule. Then you add `TRINO_PASSWORD` and you are done. Guide: https://bench.lakedive.org/docs/install
- **Docker Compose for one machine, or GitLab alone with no server** (#92). `docker compose up -d` with a short `.env`, or one `docker run ... setup --pages` that serves the site on GitLab Pages.
- **Upgrades are the same commands** (#92). Pull the new image and run `helm upgrade`; the project's `LAKEDIVE_IMAGE` variable moves to the new version by itself.
- **Docs pages** (#92). https://bench.lakedive.org/docs now shows the repository's guides as docs pages with a sidebar, "On this page" and Copy on every code block. New guides: install and AI agents.
- **Clear guides for profiles, ExternalSecret support in the chart** (#90, #91). How to add a cluster profile, several Trino users, and secrets from the External Secrets Operator (any operator version, your existing SecretStore).

## Upgrading from 0.2.0

The separate `bench-site` image is gone; the site is inside the `bench` image. Install 0.3.0 once as in the install guide, with the same GitLab project: the setup keeps your files and profiles and only adds what is missing. The `runner` and `mcp` images are still published for 0.2.0 installs.

**Full Changelog**: https://github.com/LakeDive/bench/compare/v0.2.0...v0.3.0
