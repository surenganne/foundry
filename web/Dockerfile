# Foundry web UI (Next.js). The API is a separate image: api/Dockerfile.
# Build context: the repository root (the workspace lockfile and ../cli/operation-contract.mjs live outside web/).
#
# FOUNDRY_API_URL is baked in at build time (Next rewrites /api/* to it) and also read at run time by server-side calls.
#   docker build -f web/Dockerfile --build-arg FOUNDRY_API_URL=http://api:8000 -t foundry-web .
FROM node:22-alpine AS deps
RUN corepack enable
WORKDIR /app
COPY package.json pnpm-lock.yaml pnpm-workspace.yaml ./
COPY web/package.json web/
COPY cli/package.json cli/
RUN pnpm install --frozen-lockfile --filter foundry-web...

FROM deps AS builder
COPY . .
ARG FOUNDRY_API_URL
ENV FOUNDRY_API_URL=${FOUNDRY_API_URL}
RUN test -n "$FOUNDRY_API_URL" || { echo "FOUNDRY_API_URL build arg is required" >&2; exit 1; }
RUN pnpm --filter foundry-web build

FROM node:22-alpine AS web
WORKDIR /app
ENV NODE_ENV=production HOSTNAME=0.0.0.0 PORT=8637
# Standalone output keeps the workspace layout (outputFileTracingRoot is the repo root), so the server lives in web/.
COPY --from=builder --chown=node:node /app/web/.next/standalone ./
COPY --from=builder --chown=node:node /app/web/.next/static ./web/.next/static
COPY --from=builder --chown=node:node /app/web/public ./web/public
USER node
EXPOSE 8637
# Goes through the rewrite, so a green check also proves web -> api connectivity.
HEALTHCHECK --interval=10s --timeout=5s --start-period=20s --retries=10 \
  CMD wget -qO- http://127.0.0.1:8637/api/health >/dev/null || exit 1
CMD ["node", "web/server.js"]
