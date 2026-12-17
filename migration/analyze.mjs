#!/usr/bin/env node
// TEMPORARY migration tooling (removed in Phase 9). Run after inventory.mjs. Read-only on source.
// Static analysis only: a *behaviour sheet*, not the contract of record — the golden recordings
// (Phase 1, differential suite) are. Writes:
//   contract/openapi.legacy.json   OpenAPI 3.1 skeleton + x-foundry static facts per operation
//   migration/server-actions.md    every server action -> backend calls (Phase 7 worklist)
//   migration/env-reconcile.md     env vars: code vs .env.example vs docs vs deploy files
import { readFileSync, readdirSync, statSync, writeFileSync, existsSync } from "node:fs";
import { join, relative, sep } from "node:path";

const ROOT = process.cwd();
const read = (p) => readFileSync(p, "utf8");
const walk = (dir, out = []) => {
  if (!existsSync(dir)) return out;
  for (const n of readdirSync(dir)) {
    if (n === "node_modules" || n === ".next" || n === ".git") continue;
    const p = join(dir, n);
    statSync(p).isDirectory() ? walk(p, out) : out.push(p);
  }
  return out;
};
const uniq = (a) => [...new Set(a)].sort();
const inv = JSON.parse(read(join(ROOT, "migration", "inventory.json")));

// ---- error helper -> HTTP status (src/lib/api-response.ts) --------------------------------------
const ERR_STATUS = {
  badRequest: 400, unauthorized: 401, forbidden: 403, notFound: 404, conflict: 409, validationError: 422,
  alreadyClaimed: 409, notClaimed: 400, invalidStatusTransition: 400, permissionDenied: 403, internal: 500, database: 500,
};
const CODE_STATUS = { BAD_REQUEST: 400, UNAUTHORIZED: 401, FORBIDDEN: 403, NOT_FOUND: 404, CONFLICT: 409, VALIDATION_ERROR: 422,
  ALREADY_CLAIMED: 409, NOT_CLAIMED: 400, INVALID_STATUS_TRANSITION: 400, PERMISSION_DENIED: 403, INTERNAL_ERROR: 500, DATABASE_ERROR: 500 };

// ---- routes -----------------------------------------------------------------------------------------
const facts = (src) => {
  const statuses = new Set();
  for (const m of src.matchAll(/\berrors\.(\w+)\(/g)) if (ERR_STATUS[m[1]]) statuses.add(ERR_STATUS[m[1]]);
  for (const m of src.matchAll(/ErrorCode\.(\w+)/g)) if (CODE_STATUS[m[1]]) statuses.add(CODE_STATUS[m[1]]);
  for (const m of src.matchAll(/new ApiError\(\s*["'`]\w+["'`]\s*,[^,]+,\s*(\d{3})/g)) statuses.add(+m[1]);
  for (const m of src.matchAll(/\bstatus:\s*(\d{3})\b/g)) statuses.add(+m[1]);
  if (/NextResponse\.redirect|redirect\(/.test(src)) statuses.add(307);
  if (/\bsuccess\(|\bpaginated\(|NextResponse\.json\(/.test(src)) statuses.add(200);
  return {
    auth: uniq([
      ...(/getAuthContext/.test(src) ? ["getAuthContext"] : []),
      ...[...src.matchAll(/auth\.type\s*[!=]==\s*["'](\w+)["']/g)].map((m) => `type:${m[1]}`),
      ...(/super-admin|isSuperAdmin|requireSuperAdmin/.test(src) ? ["super_admin"] : []),
      ...(/oidc|user-session|getSessionUser/.test(src) ? ["session/oidc"] : []),
    ]),
    access: uniq([...src.matchAll(/\b(require(?:Project|Entity|Group)\w*|get(?:Project|Group)Access)\b/g)].map((m) => m[1])),
    statuses: [...statuses].sort((a, b) => a - b),
    query: uniq([...src.matchAll(/searchParams\.(?:get|getAll|has)\(\s*["'`](\w+)["'`]/g)].map((m) => m[1])
      .concat(/parsePagination\(/.test(src) ? ["page", "pageSize"] : [])),
    body: /request\.json\(\)|req\.json\(\)|parseBody\(/.test(src),
    zod: /from ["']zod["']/.test(src),
    paginated: /paginated\(|parsePagination\(/.test(src),
    cookies: /cookies\.set|set-cookie|setCookie|serializeCookie|getCookieOptions/i.test(src),
    throttled: /throttle|rateLimit|RateLimiter/i.test(src),
    wrapped: /withErrorHandler/.test(src),
  };
};

const paths = {};
for (const r of inv.rows.filter((x) => x.kind === "route")) {
  const f = facts(read(join(ROOT, r.file)));
  r.facts = f;
  const oaPath = r.path.replace(/\{(\w+):path\}/g, "{$1}");
  const params = [...oaPath.matchAll(/\{(\w+)\}/g)].map((m) => ({ name: m[1], in: "path", required: true, schema: { type: "string" } }))
    .concat(f.query.map((q) => ({ name: q, in: "query", required: false, schema: { type: "string" } })));
  const responses = {};
  for (const s of f.statuses.length ? f.statuses : [200]) {
    responses[s] = s < 400
      ? { description: s === 200 ? "Success envelope" : "Non-error response", ...(s === 200 ? { content: { "application/json": { schema: { $ref: "#/components/schemas/ApiSuccess" } } } } : {}) }
      : { description: "Error envelope", content: { "application/json": { schema: { $ref: "#/components/schemas/ApiError" } } } };
  }
  (paths[oaPath] ??= {})[r.method.toLowerCase()] = {
    operationId: `${r.method.toLowerCase()}_${oaPath.replace(/[^A-Za-z0-9]+/g, "_").replace(/^_|_$/g, "")}`,
    tags: [oaPath.split("/")[2] ?? "root"],
    parameters: params,
    ...(f.body ? { requestBody: { required: true, content: { "application/json": { schema: { type: "object", description: f.zod ? "zod-validated; see source" : "ad-hoc validation; see source" } } } } } : {}),
    responses,
    "x-foundry": { source: r.file, sse: r.sse, ...f },
  };
}
const openapi = {
  openapi: "3.1.0",
  info: { title: "Foundry legacy API (static behaviour sheet)", version: "legacy", description: "Generated from source by migration/analyze.mjs. Skeleton only: request/response bodies are NOT fully described; the golden recordings are the contract of record." },
  paths,
  components: { schemas: {
    ApiSuccess: { type: "object", required: ["success", "data"], properties: { success: { const: true }, data: {}, meta: { type: "object", properties: { page: { type: "integer" }, pageSize: { type: "integer" }, total: { type: "integer" } } } } },
    ApiError: { type: "object", required: ["success", "error"], properties: { success: { const: false }, error: { type: "object", required: ["code", "message"], properties: { code: { enum: Object.keys(CODE_STATUS) }, message: { type: "string" }, details: {} } } } },
  } },
};
writeFileSync(join(ROOT, "contract", "openapi.legacy.json"), JSON.stringify(openapi, null, 2) + "\n");

// ---- server actions -> backend calls -------------------------------------------------------------------
const actionRows = inv.rows.filter((r) => r.kind === "server_action");
const byFile = {};
for (const r of actionRows) (byFile[r.file] ??= []).push(r);
const md = [];
for (const [file, rows] of Object.entries(byFile).sort()) {
  const src = read(join(ROOT, file));
  const ns = new Map(), named = new Map();
  for (const m of src.matchAll(/^import\s+(?:type\s+)?([^;]*?)\s+from\s+["'](@\/services\/([^"']+))["']/gm)) {
    const svc = m[3];
    const nsM = m[1].match(/\*\s+as\s+(\w+)/);
    if (nsM) ns.set(nsM[1], svc);
    for (const n of (m[1].match(/\{([^}]*)\}/)?.[1] ?? "").split(",").map((s) => s.trim().split(/\s+as\s+/).pop()).filter(Boolean)) named.set(n, svc);
  }
  const heads = [...src.matchAll(/^export\s+async\s+function\s+(\w+)/gm)];
  heads.forEach((h, i) => {
    const body = src.slice(h.index, heads[i + 1]?.index ?? src.length);
    const calls = new Set();
    for (const [a, svc] of ns) for (const m of body.matchAll(new RegExp(`\\b${a}\\.(\\w+)\\(`, "g"))) calls.add(`${svc}.${m[1]}`);
    for (const [n, svc] of named) if (new RegExp(`\\b${n}\\(`).test(body)) calls.add(`${svc}.${n}`);
    const row = rows.find((r) => r.name === h[1]);
    if (!row) return;
    row.calls = [...calls].sort();
    row.prisma_direct = /\bprisma\./.test(body);
    row.revalidates = uniq([...body.matchAll(/revalidatePath\(\s*([^)]*)\)/g)].map((m) => m[1].trim()));
    row.redirects = /\bredirect\(/.test(body);
    row.auth = /getServerAuthContext|auth-server|getAuthContext/.test(body) ? "server-auth" : "none-detected";
  });
  md.push(`### \`${file}\``, "", "| action | backend calls | prisma direct | revalidates | redirects | auth |", "|---|---|---|---|---|---|",
    ...rows.map((r) => `| ${r.name} | ${(r.calls ?? []).map((c) => `\`${c}\``).join("<br>") || "—"} | ${r.prisma_direct ? "YES" : ""} | ${(r.revalidates ?? []).join("<br>")} | ${r.redirects ? "yes" : ""} | ${r.auth ?? ""} |`), "");
}
const direct = actionRows.filter((r) => r.prisma_direct).length;
const noCalls = actionRows.filter((r) => !(r.calls?.length) && !r.prisma_direct).length;
writeFileSync(join(ROOT, "migration", "server-actions.md"),
  `# Server actions → backend calls (Phase 7 worklist)\n\nGenerated by migration/analyze.mjs. ${actionRows.length} actions in ${Object.keys(byFile).length} files; ${direct} touch Prisma directly (need a new service/endpoint in FastAPI); ${noCalls} show no service call (review by hand — helper-only or indirect).\nEach row needs a target FastAPI endpoint and an e2e test before the action file is deleted. \`revalidatePath\` calls show which UI caches must be refreshed after the call.\n\n${md.join("\n")}`);

// ---- env reconcile ------------------------------------------------------------------------------------------
const textOf = (paths) => paths.filter(existsSync).map(read).join("\n");
const docsText = textOf([...walk(join(ROOT, "docs")).filter((p) => p.endsWith(".md")), join(ROOT, "README.md"), join(ROOT, "CLAUDE.md")]);
const deployFiles = [join(ROOT, "Dockerfile"), join(ROOT, "docker-compose.yml"), join(ROOT, "docker-compose.local.yml"), join(ROOT, "docker-entrypoint.sh"),
  ...walk(join(ROOT, "docker")), ...walk(join(ROOT, "deploy")), ...walk(join(ROOT, "packages", "foundry-cdk", "lib")), join(ROOT, "install.sh")];
const deployText = textOf(deployFiles);
const exampleText = existsSync(join(ROOT, ".env.example")) ? read(join(ROOT, ".env.example")) : "";
const exampleKeys = new Set([...exampleText.matchAll(/^#?\s*([A-Z][A-Z0-9_]+)=/gm)].map((m) => m[1]));
const has = (t, n) => new RegExp(`\\b${n}\\b`).test(t);
const envRows = inv.rows.filter((r) => r.kind === "env_var");
const codeNames = new Set(envRows.map((r) => r.name));
const infraOnly = uniq([...deployText.matchAll(/\$\{?([A-Z][A-Z0-9_]{3,})\}?|^\s*(?:-\s*)?([A-Z][A-Z0-9_]{3,})\s*[:=]/gm)].map((m) => m[1] ?? m[2]))
  .filter((n) => !codeNames.has(n) && /^(DB_|DATABASE|REDIS|NEXTAUTH|AUTH_|SUPER_|DEFAULT_|POSTGRES|PGLITE|FOUNDRY|NODE_|PORT|HOSTNAME)/.test(n));
writeFileSync(join(ROOT, "migration", "env-reconcile.md"),
  `# Env var reconciliation (generated)\n\n| var | read in code (files) | .env.example | docs | deploy files |\n|---|---|---|---|---|\n` +
  envRows.map((r) => `| \`${r.name}\` | ${r.files.length} | ${exampleKeys.has(r.name) ? "yes" : "**no**"} | ${has(docsText, r.name) ? "yes" : "**no**"} | ${has(deployText, r.name) ? "yes" : "no"} |`).join("\n") +
  `\n\n## Referenced by deploy files but never read by JS/TS code (shell/infra-only; must be handled by the new entrypoint/compose/CDK)\n${infraOnly.map((n) => `- \`${n}\``).join("\n") || "none"}\n`);

writeFileSync(join(ROOT, "migration", "inventory.json"), JSON.stringify(inv, null, 2));
const opCount = Object.values(paths).reduce((n, o) => n + Object.keys(o).length, 0);
console.log(`openapi operations: ${opCount}; actions analysed: ${actionRows.length} (prisma-direct ${direct}, no-call ${noCalls}); env rows: ${envRows.length}`);
