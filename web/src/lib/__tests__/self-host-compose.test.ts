import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { execFileSync, spawnSync } from "node:child_process";
import { mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { fileURLToPath } from "node:url";
import { join } from "node:path";

const root = fileURLToPath(new URL("../../../../", import.meta.url)); // repository root (this file is web/src/lib/__tests__)
const repo = (path: string) => join(root, path);

const composeAvailable = spawnSync("docker", ["compose", "version"], {
  stdio: "ignore",
}).status === 0;

describe("PostgreSQL deployment recommendations", () => {
  it("defaults the self-host template and recommended Compose files to PostgreSQL 17", () => {
    expect(readFileSync(repo("deploy/self-host/.env.example"), "utf8")).toContain("POSTGRES_IMAGE=postgres:17-alpine\n");
    expect(readFileSync(repo("deploy/self-host/compose.yml"), "utf8")).toContain("${POSTGRES_IMAGE:-postgres:17-alpine}");
    expect(readFileSync(repo("docker-compose.yml"), "utf8")).toContain("image: postgres:17-alpine");
    for (const directory of [".", "deploy/self-host"]) {
      for (const filename of readdirSync(repo(directory)).filter(name => /\.ya?ml$/.test(name) && name !== "pnpm-lock.yaml")) {
        const path = join(directory, filename);
        expect(readFileSync(repo(path), "utf8"), path).not.toMatch(/postgres:16(?:\D|$)/);
      }
    }
  });

  it.each([
    "docs/ARCHITECTURE.md", "docs/DOCKER.md",
    "docs/SELF_HOST.md", 
  ])("recommends PostgreSQL 17 in %s", path => {
    const content = readFileSync(repo(path), "utf8");
    expect(content).toMatch(/PostgreSQL 17|postgres:17-alpine/);
    expect(content).not.toContain("postgres:16-alpine");
  });

  it.each([
    ["docs/SELF_HOST.md", "cannot open an existing PostgreSQL 16 data volume", "fresh volume", "Never run"],
    ["docs/DOCKER.md", "cannot open a PostgreSQL 16 data volume", "fresh volume", "never run"]
  ])("warns against reusing PG16 volumes or deleting recovery data in %s", (path, warning, freshVolume, prohibition) => {
    const content = readFileSync(repo(path), "utf8");
    expect(content).toContain(warning);
    expect(content).toContain(freshVolume);
    expect(content).toContain("`pg_dump`");
    expect(content).toContain("`pg_restore`");
    expect(content).toContain(`${prohibition} \`docker compose down -v\``);
  });
});

describe.skipIf(!composeAvailable)("portable self-host Compose contract", () => {
  let fixture: string;
  const configDirectory = repo("deploy/self-host");
  const environment: NodeJS.ProcessEnv = {
    NODE_ENV: "test",
    PATH: process.env.PATH,
    HOME: process.env.HOME,
    DOCKER_CONFIG: process.env.DOCKER_CONFIG,
  };
  const values: Record<string, string> = {
    FOUNDRY_WEB_IMAGE: "foundryaidlc/foundry-web:fixture",
    FOUNDRY_API_IMAGE: "foundryaidlc/foundry-api:fixture",
    POSTGRES_PASSWORD: "private-fixture-db-value",
    NEXTAUTH_SECRET: "private-fixture-signing-value",
    DEFAULT_USER: "fixture@example.invalid",
    DEFAULT_PASSWORD: "private-fixture-login-value",
    FOUNDRY_PORT: "18637",
    FOUNDRY_PUBLIC_URL: "https://foundry.example.invalid",
    CLOUDFLARED_IMAGE: "cloudflare/cloudflared:2025.4.0",
  };

  beforeAll(() => {
    fixture = mkdtempSync(join(tmpdir(), "foundry-compose-contract-"));
    writeFileSync(join(fixture, "token"), "not-a-real-tunnel-token", { mode: 0o600 });
    values.CLOUDFLARED_TOKEN_FILE = join(fixture, "token");
    values.FOUNDRY_TLS_CERT_FILE = join(fixture, "server.crt");
    values.FOUNDRY_TLS_KEY_FILE = join(fixture, "server.key");
    writeFileSync(values.FOUNDRY_TLS_CERT_FILE, "fixture-certificate", { mode: 0o600 });
    writeFileSync(values.FOUNDRY_TLS_KEY_FILE, "fixture-private-key", { mode: 0o600 });
  });

  afterAll(() => rmSync(fixture, { recursive: true, force: true }));

  function render(mode?: "local" | "tunnel", overrides: Record<string, string> = {}, lanHttps = false) {
    const envFile = join(fixture, "fixture.env");
    writeFileSync(envFile, Object.entries({ ...values, ...overrides })
      .map(([name, value]) => `${name}=${value}`).join("\n"), { mode: 0o600 });
    const args = ["compose", "--project-name", "foundry-contract", "--env-file", envFile,
      "-f", join(configDirectory, "compose.yml")];
    if (mode) args.push("-f", join(configDirectory, `compose.${mode}.yml`));
    if (lanHttps) args.push("-f", join(configDirectory, "compose.lan-https.yml"));
    return JSON.parse(execFileSync("docker", [...args, "config", "--format", "json"], {
      env: environment,
      stdio: ["ignore", "pipe", "pipe"],
    }).toString());
  }

  it("keeps the base topology private, persistent and single-instance", () => {
    const config = render();
    expect(Object.keys(config.services).sort()).toEqual(["api", "db", "web"]);
    for (const service of Object.values(config.services) as Record<string, unknown>[]) {
      expect(service.ports).toBeUndefined();
      expect(service.container_name).toBeUndefined();
      expect(service.restart).toBe("unless-stopped");
    }
    expect(config.services.api.environment.REDIS_URL).toBeUndefined();
    expect(config.services.api.environment.DB_HOST).toBeUndefined();
    expect(config.services.web.environment.FOUNDRY_API_URL).toBe("http://api:8000");
    expect(config.services.api.environment.DATABASE_URL).toBe(
      `postgresql://foundry:${values.POSTGRES_PASSWORD}@db:5432/foundry?sslmode=disable`,
    );
    expect(config.services.db.image).toBe("postgres:17-alpine");
    expect(config.services.api.depends_on.db.condition).toBe("service_healthy");
    expect(config.services.web.depends_on.api.condition).toBe("service_healthy");
    expect(config.services.web.healthcheck.test.join(" ")).toContain("/api/health");
    expect(config.volumes["app-data"]).toBeUndefined();
    expect(config.services.db.volumes[0].target).toBe("/var/lib/postgresql/data");
    expect(config.volumes["db-data"].name).toBe("foundry-contract_db-data");
  });

  it("exposes a configurable LAN HTTP port on all IPv4 interfaces in local mode", () => {
    const config = render("local");
    expect(config.services.web.ports).toHaveLength(1);
    expect(config.services.web.ports[0]).toMatchObject({
      host_ip: "0.0.0.0", published: "18637", target: 8637,
    });
    expect(config.services.db.ports).toBeUndefined();
    expect(config.services.api.environment.COOKIE_SECURE).toBe("false");
    expect(config.services.api.environment.NEXTAUTH_URL).toBe("http://localhost:18637");
  });

  it("retains port 8637 for manual Compose rather than the installer default", () => {
    const config = render("local", { FOUNDRY_PORT: "" });
    expect(config.services.web.ports).toEqual([
      expect.objectContaining({ host_ip: "0.0.0.0", published: "8637", target: 8637 }),
    ]);
    expect(config.services.api.environment.NEXTAUTH_URL).toBe("http://localhost:8637");
  });

  it("allows an explicit tested PostgreSQL image override", () => {
    expect(render("local", { POSTGRES_IMAGE: "postgres:17.6-alpine" }).services.db.image).toBe("postgres:17.6-alpine");
  });

  it.each(["local", "tunnel"] as const)("adds HTTPS without changing the %s origin or database", mode => {
    const original = render(mode);
    const config = render(mode, {}, true);
    expect(config.services.web).toEqual(original.services.web);
    expect(config.services.api).toEqual(original.services.api);
    expect(config.services.db).toEqual(original.services.db);
    if (mode === "tunnel") expect(config.services.cloudflared).toEqual(original.services.cloudflared);
    const proxy = config.services["lan-https"];
    expect(proxy.image).toMatch(/^nginx@sha256:[a-f0-9]{64}$/);
    expect(proxy.ports).toEqual([
      expect.objectContaining({ host_ip: "0.0.0.0", published: "18638", target: 8443 }),
    ]);
    expect(proxy.read_only).toBe(true);
    expect(proxy.depends_on.web.condition).toBe("service_healthy");
    expect(proxy.tmpfs).toEqual(["/var/cache/nginx", "/var/run"]);
    expect(proxy.volumes.map((volume: { source: string }) => volume.source)).toEqual([
      join(configDirectory, "nginx.lan-https.conf"), values.FOUNDRY_TLS_CERT_FILE, values.FOUNDRY_TLS_KEY_FILE,
    ]);
    for (const mount of proxy.volumes) {
      expect(mount).toMatchObject({ type: "bind", read_only: true });
      expect(mount.bind?.create_host_path).not.toBe(true);
    }
    expect(proxy.healthcheck.test.join(" ")).toContain("https://127.0.0.1:8443/api/health");
  });

  it("allows explicit HTTPS port and image selection", () => {
    const config = render("local", { FOUNDRY_HTTPS_PORT: "28638", FOUNDRY_HTTPS_IMAGE: "nginx:test-fixture" }, true);
    expect(config.services["lan-https"].ports[0].published).toBe("28638");
    expect(config.services["lan-https"].image).toBe("nginx:test-fixture");
  });

  it.each(["FOUNDRY_TLS_CERT_FILE", "FOUNDRY_TLS_KEY_FILE"])("rejects HTTPS without %s", name => {
    expect(() => render("local", { [name]: "" }, true)).toThrow();
  });

  it("preserves secure cookies, streaming, WebSocket headers and Docker DNS in the proxy", () => {
    const config = readFileSync(join(configDirectory, "nginx.lan-https.conf"), "utf8");
    for (const directive of [
      "listen 8443 ssl;", "ssl_protocols TLSv1.2 TLSv1.3;", "set $foundry_origin http://web:8637;",
      "resolver 127.0.0.11 valid=10s ipv6=off;", "proxy_pass $foundry_origin;", "proxy_cookie_flags ~ secure;",
      "proxy_set_header Host $http_host;", "proxy_set_header X-Forwarded-Proto https;", "proxy_http_version 1.1;",
      "proxy_set_header Upgrade $http_upgrade;", "proxy_set_header Connection $connection_upgrade;",
      "proxy_buffering off;", "proxy_read_timeout 3600s;",
    ]) expect(config).toContain(directive);
  });

  it("keeps Tunnel mode private and supplies the token through a file", () => {
    const config = render("tunnel");
    expect(Object.keys(config.services).sort()).toEqual(["api", "cloudflared", "db", "web"]);
    for (const service of Object.values(config.services) as Record<string, unknown>[]) {
      expect(service.ports).toBeUndefined();
    }
    expect(config.services.api.environment.COOKIE_SECURE).toBe("true");
    expect(config.services.api.environment.NEXTAUTH_URL).toBe(values.FOUNDRY_PUBLIC_URL);
    expect(config.services.cloudflared.command).toEqual([
      "tunnel", "--no-autoupdate", "run", "--token-file", "/run/secrets/tunnel_token",
    ]);
    expect(config.services.cloudflared.secrets[0].source).toBe("tunnel_token");
    expect(config.secrets.tunnel_token.file).toBe(values.CLOUDFLARED_TOKEN_FILE);
    expect(JSON.stringify(config)).not.toContain("not-a-real-tunnel-token");
  });

  it.each(["FOUNDRY_WEB_IMAGE", "FOUNDRY_API_IMAGE", "NEXTAUTH_SECRET", "POSTGRES_PASSWORD", "DEFAULT_USER", "DEFAULT_PASSWORD"])(
    "rejects missing required local value %s", (name) => {
      expect(() => render("local", { [name]: "" })).toThrow();
    },
  );

  it.each(["FOUNDRY_PUBLIC_URL", "CLOUDFLARED_IMAGE", "CLOUDFLARED_TOKEN_FILE"])(
    "rejects missing required Tunnel value %s", (name) => {
      expect(() => render("tunnel", { [name]: "" })).toThrow();
    },
  );
});
