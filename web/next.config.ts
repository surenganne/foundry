import type { NextConfig } from "next";
import { join } from "node:path";
import createNextIntlPlugin from "next-intl/plugin";

const withNextIntl = createNextIntlPlugin("./src/i18n/request.ts");

// Every /api/* request (browser fetches and SSE) is proxied to the API, so cookies, CORS and client URLs stay
// same-origin. Middleware (cookie renewal) runs first. Production images pass FOUNDRY_API_URL at build time.
const apiOrigin = (process.env.FOUNDRY_API_URL ?? "http://localhost:8000").replace(/\/+$/, "");

const nextConfig: NextConfig = {
  output: "standalone",
  // The workspace root (where pnpm-lock.yaml lives), so the standalone trace also covers ../cli/operation-contract.mjs.
  outputFileTracingRoot: join(__dirname, ".."),
  // The rewrite proxy drops a request after 30s of socket inactivity by default, which is exactly the API's SSE heartbeat
  // interval (HEARTBEAT_S in api/app/api/events.py). 15 min keeps streams and slow requests alive.
  experimental: { proxyTimeout: 15 * 60 * 1000 },
  async rewrites() {
    return { beforeFiles: [{ source: "/api/:path*", destination: `${apiOrigin}/api/:path*` }], afterFiles: [], fallback: [] };
  },
  // Credential URLs must not enter Next's development request logs.
  logging: { incomingRequests: { ignore: [/^\/login\/local\/accept(?:\?|$)/] } },
  // pino uses Node.js built-ins that webpack cannot resolve in Edge Runtime.
  serverExternalPackages: ["pino"],
  // remark-pdf → jpeg-exif requires 'fs' which is unavailable in browser.
  // Stub it out on client side for both Turbopack (dev) and webpack (build).
  turbopack: {
    resolveAlias: {
      fs: { browser: "./src/lib/empty.ts" },
    },
  },
  webpack: (config, { isServer }) => {
    if (!isServer) {
      config.resolve.fallback = {
        ...config.resolve.fallback,
        fs: false,
      };
    }
    return config;
  },
};

export default withNextIntl(nextConfig);
