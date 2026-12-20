import { defineConfig } from "vitest/config";

export default defineConfig({
  test: {
    reporters: process.env.GITHUB_ACTIONS === "true" ? ["default", "github-actions"] : ["default"],
    globals: true,
    environment: "node",
    setupFiles: ["./vitest.setup.mjs"],
    include: ["__tests__/**/*.test.mjs"],
    exclude: ["node_modules"],
  },
});
