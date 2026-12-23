# On-prem LakeDive MCP Server (GitLab or GitHub SSO)
# Optional Nexus/Artifactory npm registry at build time:
#   docker build --build-arg NPM_REGISTRY=https://nexus.internal/repository/npm-group/ -t registry.internal/lakedive/mcp:v0.2.0 mcp/
FROM node:22-alpine AS build
ARG NPM_REGISTRY=""
WORKDIR /app
COPY package.json ./
RUN if [ -n "$NPM_REGISTRY" ]; then npm config set registry "$NPM_REGISTRY"; fi \
    && npm install --no-audit --no-fund
COPY src ./src
RUN npx tsc src/index.ts --outDir dist --module esnext --target es2022 --moduleResolution bundler --skipLibCheck

FROM node:22-alpine
WORKDIR /app
COPY --from=build /app/dist ./dist
COPY server.mjs progress-db.mjs ./
ENV PORT=8787
EXPOSE 8787
# node:sqlite (the progress database) still prints an ExperimentalWarning on Node 22.
CMD ["node", "--disable-warning=ExperimentalWarning", "server.mjs"]
