# On-prem LakeDive MCP Server (GitLab or GitHub SSO)
FROM node:22-alpine AS build
WORKDIR /app
COPY package.json ./
RUN npm install --no-audit --no-fund
COPY src ./src
RUN npx tsc src/index.ts --outDir dist --module esnext --target es2022 --moduleResolution bundler --skipLibCheck

FROM node:22-alpine
WORKDIR /app
COPY --from=build /app/dist ./dist
COPY server.mjs ./
ENV PORT=8787
EXPOSE 8787
CMD ["node", "server.mjs"]
