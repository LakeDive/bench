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
#     --build-arg NPM_REGISTRY=https://nexus.internal/repository/npm-group/ -t registry.internal/lakedive/bench:v0.3.0 .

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
ENV UV_DEFAULT_INDEX=${UV_DEFAULT_INDEX}
ENV UV_INSECURE_HOST=${UV_INSECURE_HOST}

RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates curl && rm -rf /var/lib/apt/lists/*
COPY --from=node:22-bookworm-slim /usr/local/bin/node /usr/local/bin/node

WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
RUN uv sync --frozen --no-dev \
    && uv tool install tpcgen-cli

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
