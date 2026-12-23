# The LakeDive image: everything an on-prem or air-gapped install needs, in one image.
#   lakedive-bench setup     prepare the GitLab project (run by the Helm chart and the Compose file)
#   lakedive-bench serve     the site and the MCP server on port 8080
#   lakedive-bench chart     print the Helm chart (.tgz)
#   lakedive-bench compose   print the Docker Compose file
#   ldbench ...              the benchmark runner, used by the GitLab CI jobs
# Nothing reaches the internet at run time.
#
# Optional package mirrors at build time:
#   docker build --build-arg UV_DEFAULT_INDEX=https://nexus.internal/repository/pypi-group/simple \
#     --build-arg NPM_REGISTRY=https://nexus.internal/repository/npm-group/ \
#     --build-arg KUBECTL_URL=https://nexus.internal/k8s/kubectl --build-arg HELM_URL=https://nexus.internal/helm.tgz \
#     -t registry.internal/lakedive/bench:v0.3.0 .

FROM node:22-bookworm-slim AS site
ARG NPM_REGISTRY=""
WORKDIR /src/web/bench
COPY web/bench/package.json web/bench/package-lock.json ./
RUN if [ -n "$NPM_REGISTRY" ]; then npm config set registry "$NPM_REGISTRY"; fi && npm ci
COPY web/bench/ ./
# the docs pages render the repository's docs/*.md
COPY docs/ /src/docs/
RUN npm run build && rm -f dist/_headers dist/_redirects

FROM node:22-bookworm-slim AS mcp
ARG NPM_REGISTRY=""
WORKDIR /app
COPY mcp/package.json ./
RUN if [ -n "$NPM_REGISTRY" ]; then npm config set registry "$NPM_REGISTRY"; fi && npm install --no-audit --no-fund
COPY mcp/src ./src
RUN npx tsc src/index.ts --outDir dist --module esnext --target es2022 --moduleResolution bundler --skipLibCheck

FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim

ARG UV_DEFAULT_INDEX=""
ARG UV_INSECURE_HOST=""
# kubectl and helm run the kubernetes cluster profiles (as in Dockerfile.runner)
ARG TARGETARCH
ARG KUBECTL_VERSION=v1.34.2
ARG HELM_VERSION=v3.19.0
ARG KUBECTL_URL=https://dl.k8s.io/release/${KUBECTL_VERSION}/bin/linux/${TARGETARCH:-amd64}/kubectl
ARG HELM_URL=https://get.helm.sh/helm-${HELM_VERSION}-linux-${TARGETARCH:-amd64}.tar.gz
# keep in sync with generator.version of the TPC benchmarks (benchmarks/*/benchmark.yaml)
ARG TPCGEN_VERSION=4.0.0
ENV UV_DEFAULT_INDEX=${UV_DEFAULT_INDEX}
ENV UV_INSECURE_HOST=${UV_INSECURE_HOST}

RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates curl && rm -rf /var/lib/apt/lists/*
RUN curl -fsSL -o /usr/local/bin/kubectl "$KUBECTL_URL" && chmod +x /usr/local/bin/kubectl \
    && curl -fsSL "$HELM_URL" | tar -xz -C /tmp && mv /tmp/linux-*/helm /usr/local/bin/helm && rm -rf /tmp/linux-* \
    && kubectl version --client && helm version --short
COPY --from=node:22-bookworm-slim /usr/local/bin/node /usr/local/bin/node

WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
# the dataset generator runs as `uvx --from tpcgen-cli==<version>`: fill uv's cache now, offline later
RUN uv sync --frozen --no-dev \
    && uvx --from "tpcgen-cli==${TPCGEN_VERSION}" tpcgen-cli --help > /dev/null

COPY --from=site /src/web/bench/dist /opt/lakedive/site
COPY --from=mcp /app/dist /opt/lakedive/mcp/dist
COPY mcp/server.mjs mcp/progress-db.mjs /opt/lakedive/mcp/
COPY deploy/helm/lakedive-bench /opt/lakedive/chart

ENV UV_OFFLINE=1
ENV PATH="/root/.local/bin:/app/.venv/bin:$PATH"
ENV PROGRESS_DIR=/var/lib/lakedive/progress DATA_DIR=/var/lib/lakedive/site-data
RUN mkdir -p /var/lib/lakedive/progress /var/lib/lakedive/site-data && chmod -R a+rwX /var/lib/lakedive
EXPOSE 8080
ENTRYPOINT ["lakedive-bench"]
CMD ["serve"]
