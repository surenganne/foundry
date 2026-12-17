#!/usr/bin/env node
// Foundry agent CLI: connects a machine's coding agents to a Foundry server.
// The server itself runs from docker-compose.yml (see docs/DEPLOYMENT.md).

import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { parseClientFlags, parseDaemonAction, daemonHelpText, loginHelpText } from "./cli/client-args.mjs";

const __dirname = dirname(fileURLToPath(import.meta.url));
const SUBCOMMANDS = new Set(["daemon", "login", "mcp", "agents", "upgrade", "update"]);

function pkgVersion() {
  return JSON.parse(readFileSync(join(__dirname, "package.json"), "utf8")).version;
}

function helpText() {
  return `
Foundry v${pkgVersion()} — AI Agent & Human collaboration platform

USAGE
  foundry upgrade [--plugins]      Upgrade npm-global CLI; optionally refresh configured plugins
  foundry update [--plugins]       Alias for upgrade (see 'foundry upgrade --help')
  foundry agents [list|add|remove]  Manage this machine's configured agents:
                                   list (default), add (detect + install plugin + seed creds),
                                   remove <name|uuid> (see 'foundry agents --help')
  foundry login [--url --api-key]   Authenticate as an agent; saves ~/.foundry/daemon.json
  foundry daemon [--url --api-key]  Connect to a Foundry server, subscribe to the agent
                                   notification stream, and wake a local headless Claude Code
                                   on task dispatch
  foundry mcp <call|whoami|list>    Native MCP client — call any tool, print this agent's
                                   UUID, or list callable tools (see 'foundry mcp --help')

OPTIONS
  -h, --help      Show this help
  -v, --version   Print the version
`;
}

async function runSubcommand(name, rest) {
  if (name === "upgrade" || name === "update") {
    const { runUpgrade } = await import("./cli/upgrade.mjs");
    return runUpgrade(rest);
  }
  if (name === "mcp") {
    const { runMcp } = await import("./cli/mcp.mjs");
    return runMcp(rest, { version: pkgVersion() });
  }
  if (name === "agents") {
    const { runAgents } = await import("./cli/agents.mjs");
    return runAgents(rest, { version: pkgVersion() });
  }

  const flags = parseClientFlags(rest);
  if (flags.help) {
    process.stdout.write(name === "login" ? loginHelpText(pkgVersion()) : daemonHelpText(pkgVersion()));
    return 0;
  }
  if (name === "login") {
    const { runLogin } = await import("./cli/login.mjs");
    return runLogin(flags);
  }
  if (name === "daemon") {
    const { runDaemon } = await import("./cli/daemon.mjs");
    return runDaemon({ ...flags, action: parseDaemonAction(rest) });
  }
  return 1;
}

const sub = process.argv[2];
if (!sub || sub === "--help" || sub === "-h") {
  process.stdout.write(helpText());
} else if (sub === "--version" || sub === "-v") {
  process.stdout.write(`${pkgVersion()}\n`);
} else if (SUBCOMMANDS.has(sub)) {
  runSubcommand(sub, process.argv.slice(3))
    .then((code) => process.exit(typeof code === "number" ? code : 0))
    .catch((err) => {
      console.error(`Fatal error in 'foundry ${sub}':`, err);
      process.exit(1);
    });
} else {
  process.stderr.write(`Unknown command '${sub}'.\n${helpText()}`);
  process.exit(1);
}
