#!/usr/bin/env node

import { readFile, readdir } from "node:fs/promises";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const expectedSkills = [
  "brainstorm-foundry",
  "foundry",
  "foundry-cli",
  "code-reviewer-foundry",
  "develop-foundry",
  "docs-foundry",
  "idea-foundry",
  "openspec-aware-foundry",
  "orchestrate-foundry",
  "proposal-foundry",
  "proposal-reviewer-foundry",
  "quick-dev-foundry",
  "research-foundry",
  "review-foundry",
  "spec-lite-foundry",
  "task-reviewer-foundry",
  "yolo-foundry",
];
const expectedPeers = [
  "@deepseek-ai/dsh-mcp-client",
  "@deepseek-ai/dsh-persona",
  "@deepseek-ai/dsh-skill-filesystem",
  "@deepseek-ai/dsh-tool-skill",
];

function assert(condition, message) {
  if (!condition) throw new Error(message);
}

const manifest = JSON.parse(await readFile(join(root, "package.json"), "utf8"));
// Version is intentionally NOT asserted — it is bumped freely (test/pre-release
// publishes decouple from the Foundry app version).
assert(manifest.private !== true, "package remains private");
assert(manifest.publishConfig?.access === "public", "package is not public");
assert(manifest.dsh?.bundle?.patch === "./cordis.patch.yml", "invalid dsh bundle patch");
assert(
  manifest.bin?.["foundry-dsh-mcp-call"] === "bin/foundry-mcp-call.mjs",
  "package-local MCP wrapper bin is missing",
);
assert(
  JSON.stringify(Object.keys(manifest.dependencies ?? {})) ===
    JSON.stringify(["@deepseek-ai/schemastery"]),
  "unexpected runtime dependencies",
);
assert(
  JSON.stringify(Object.keys(manifest.peerDependencies ?? {}).sort()) ===
    JSON.stringify(expectedPeers),
  "unexpected peer dependencies",
);

const actualSkills = (await readdir(join(root, "skills"), { withFileTypes: true }))
  .filter((entry) => entry.isDirectory())
  .map((entry) => entry.name)
  .sort();
assert(
  JSON.stringify(actualSkills) === JSON.stringify(expectedSkills),
  `unexpected skill set: ${actualSkills.join(", ")}`,
);
for (const name of expectedSkills) {
  const text = await readFile(join(root, "skills", name, "SKILL.md"), "utf8");
  const frontmatter = text.match(/^---\n([\s\S]*?)\n---\n/);
  assert(frontmatter, `${name}: missing frontmatter`);
  assert(
    frontmatter[1].match(/^name:\s*(\S+)\s*$/m)?.[1] === name,
    `${name}: frontmatter name mismatch`,
  );
  assert(
    (frontmatter[1].match(/^description:\s*(.+)$/m)?.[1] ?? "").trim().length > 20,
    `${name}: missing description`,
  );
}
const openSpecSkill = await readFile(
  join(root, "skills", "openspec-aware-foundry", "SKILL.md"),
  "utf8",
);
assert(openSpecSkill.includes("FOUNDRY_MCP_CALL"), "OpenSpec skill does not use package wrapper");
assert(!openSpecSkill.includes("$DSH_HOME"), "OpenSpec skill retains DSH_HOME wrapper contract");

const patch = await readFile(join(root, "cordis.patch.yml"), "utf8");
for (const row of [
  "@foundry/dsh",
  "@deepseek-ai/dsh-mcp-client",
  "@deepseek-ai/dsh-skill-filesystem",
  "@deepseek-ai/dsh-tool-skill",
  "@foundry/dsh/persona",
  "plugin: '@deepseek-ai/dsh-persona'",
  "customSkillDirs",
  "createRequire(baseUrl)",
  "text: |-",
  "foundryDshConfig.url",
  "foundryDshConfig.apiKey",
]) {
  assert(patch.includes(row), `bundle patch missing ${row}`);
}
for (const forbidden of ["$DSH_HOME", "agent-presets", "dshHome:", "fnd_"]) {
  assert(!patch.includes(forbidden), `bundle patch contains forbidden value ${forbidden}`);
}

console.log(`foundry-dsh package validation passed (${expectedSkills.length} skills)`);
