// TEMPORARY (removed in Phase 9). Runs only migration/*.snap.test.ts with the app's path aliases.
import { defineConfig } from "vitest/config";
import path from "path";

const root = path.resolve(__dirname, "..");
export default defineConfig({
  root,
  resolve: {
    alias: [
      { find: "@/generated/prisma/client", replacement: path.resolve(root, "src/__mocks__/prisma-client.ts") },
      { find: "@", replacement: path.resolve(root, "src") },
    ],
  },
  test: { globals: true, environment: "node", include: ["migration/*.snap.test.ts"], testTimeout: 60_000 },
});
