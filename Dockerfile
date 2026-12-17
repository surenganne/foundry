# Foundry web UI (Next.js). The API is a separate image: backend/Dockerfile.
#
# FOUNDRY_API_URL is baked in at build time (Next rewrites /api/* to it) and also read at run time by server-side calls.
#   docker build --build-arg FOUNDRY_API_URL=http://api:8000 -t foundry-web .
FROM node:22-alpine AS deps
RUN corepack enable
WORKDIR /app
COPY package.json pnpm-lock.yaml* ./
RUN pnpm install --frozen-lockfile

FROM deps AS builder
COPY . .
ARG FOUNDRY_API_URL
ENV FOUNDRY_API_URL=${FOUNDRY_API_URL}
RUN test -n "$FOUNDRY_API_URL" || { echo "FOUNDRY_API_URL build arg is required" >&2; exit 1; }
RUN pnpm build

FROM node:22-alpine AS web
WORKDIR /app
ENV NODE_ENV=production HOSTNAME=0.0.0.0 PORT=8637
COPY --from=builder --chown=node:node /app/.next/standalone ./
COPY --from=builder --chown=node:node /app/.next/static ./.next/static
COPY --from=builder --chown=node:node /app/public ./public
USER node
EXPOSE 8637
# Goes through the rewrite, so a green check also proves web -> api connectivity.
HEALTHCHECK --interval=10s --timeout=5s --start-period=20s --retries=10 \
  CMD wget -qO- http://127.0.0.1:8637/api/health >/dev/null || exit 1
CMD ["node", "server.js"]
