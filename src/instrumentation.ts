export async function register() {
  if (process.env.NEXT_RUNTIME === "nodejs") {
    // Startup security check (GitHub issue #559): logs only, never throws,
    // never sets a fallback secret. Must run before any service is loaded.
    const { warnOnInsecureNextAuthSecret } = await import("./lib/secret-check");
    warnOnInsecureNextAuthSecret();
    // With the FastAPI backend (FOUNDRY_API_URL set) its own listener fans activities out; running both would
    // notify twice. Set this at runtime as well as build time.
    if (!process.env.FOUNDRY_API_URL) await import("./services/notification-listener");
  }
}
