# On-prem single-container LakeDive Bench UI (Kubernetes / OpenShift / Docker)
# Build after running:
#   uv run bencholap data build --results <results-dir> --out web/bench/public
#   docker build -t lakedive-bench-site web/bench
#   docker run -p 8080:8080 lakedive-bench-site

FROM node:22-alpine AS build
ARG NPM_REGISTRY=""
WORKDIR /app
COPY package.json package-lock.json ./
RUN if [ -n "$NPM_REGISTRY" ]; then npm config set registry "$NPM_REGISTRY"; fi \
    && npm ci
COPY . .
RUN npm run build

FROM nginx:1.27-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 8080
CMD ["nginx", "-g", "daemon off;"]
