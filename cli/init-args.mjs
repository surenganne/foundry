// cli/init-args.mjs
// Argument parsing + help text for `foundry init` (idea c055e285, A1). Pure and
// side-effect-free so it is unit-testable — foundry.mjs (which runs side effects
// at import) imports these helpers, mirroring cli/client-args.mjs.
//
// Zero dependencies — ships verbatim in the npm package alongside foundry.mjs.

/**
 * Parse `foundry init` flags out of an arg list. Recognizes:
 *   --agents <csv>   comma-separated agent ids (space + `=` forms), repeatable
 *                    (values accumulate); e.g. `--agents claude,codex`
 *   --all            configure every supported agent
 *   --yes / -y       skip confirmations (implied when non-TTY)
 *   --url <url>      Foundry URL (space + `=`) — for the credential-seed step
 *   --api-key <k>    Foundry API key (space + `=`)
 *   --help / -h
 *
 * Only keys that appear are set, so callers can distinguish "unset" from a
 * falsy value. `agents` is normalized to a de-duped, order-preserving array of
 * lowercased ids (empty tokens dropped); absent ⇒ `agents` is unset.
 *
 * @param {string[]} argv
 * @returns {{ agents?: string[], all?: boolean, yes?: boolean, url?: string,
 *   apiKey?: string, dshProfile?: string, hermesCwd?: string, daemonAutostart?: boolean, noLinger?: boolean,
 *   daemonWake?: string[], daemonWakeAll?: boolean, help?: boolean }}
 */
export function parseInitFlags(argv) {
  const out = {};
  /** @type {string[]} */
  const agentTokens = [];
  /** @type {string[]} */
  const daemonWakeTokens = [];
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === "--agents") agentTokens.push(argv[i + 1] ?? "");
    else if (a.startsWith("--agents=")) agentTokens.push(a.slice("--agents=".length));
    else if (a === "--all") out.all = true;
    else if (a === "--yes" || a === "-y") out.yes = true;
    else if (a === "--daemon-autostart") out.daemonAutostart = true;
    else if (a === "--no-linger") out.noLinger = true;
    else if (a === "--daemon-wake-all") out.daemonWakeAll = true;
    else if (a === "--daemon-wake") daemonWakeTokens.push(argv[i + 1] ?? "");
    else if (a.startsWith("--daemon-wake=")) daemonWakeTokens.push(a.slice("--daemon-wake=".length));
    else if (a === "--url") out.url = argv[i + 1];
    else if (a.startsWith("--url=")) out.url = a.slice("--url=".length);
    else if (a === "--api-key") out.apiKey = argv[i + 1];
    else if (a.startsWith("--api-key=")) out.apiKey = a.slice("--api-key=".length);
    else if (a === "--dsh-profile") out.dshProfile = argv[i + 1];
    else if (a.startsWith("--dsh-profile=")) out.dshProfile = a.slice("--dsh-profile=".length);
    else if (a === "--hermes-cwd") out.hermesCwd = argv[i + 1];
    else if (a.startsWith("--hermes-cwd=")) out.hermesCwd = a.slice("--hermes-cwd=".length);
    else if (a === "--help" || a === "-h") out.help = true;
  }
  // Normalize a comma-separated, repeatable token list into a de-duped lowercased id
  // array (shared shape for --agents and --daemon-wake).
  const normalizeIds = (tokens) => {
    const seen = new Set();
    /** @type {string[]} */
    const ids = [];
    for (const tok of tokens) {
      for (const raw of String(tok).split(",")) {
        const id = raw.trim().toLowerCase();
        if (id && !seen.has(id)) {
          seen.add(id);
          ids.push(id);
        }
      }
    }
    return ids;
  };
  if (agentTokens.length) {
    // Even a `--agents ""`/`--agents ,` that yields nothing still marks intent to
    // pass agents explicitly; expose the (possibly empty) array so the selector
    // can tell "user tried to specify agents" from "user gave no --agents at all".
    out.agents = normalizeIds(agentTokens);
  }
  if (daemonWakeTokens.length) out.daemonWake = normalizeIds(daemonWakeTokens);
  return out;
}

/**
 * Help text for `foundry agents add [--help]` (formerly `foundry init`). Pure —
 * takes the version so the caller (which already read package.json) does no IO here.
 * @param {string} version
 * @returns {string}
 */
export function initHelpText(version) {
  return `
Foundry agents add v${version} — one command to configure this machine's coding agents
for Foundry. Detects installed agents, lets you pick which to configure, installs
each one's Foundry plugin via that agent's own marketplace, and captures your
Foundry credentials once into ~/.foundry/daemon.json. (Formerly \`foundry init\`.)

USAGE
  foundry agents add                          Interactive: detect, select, configure
  foundry agents add --all                    Configure every supported agent
  foundry agents add --agents claude,codex    Configure only the named agents

OPTIONS
  --agents <a,b>           Comma-separated agent ids to configure (repeatable).
                           Valid ids come from the adapter registry; an unknown
                           id is rejected with the list of valid ids.
  --all                    Configure every supported agent.
  --url <url>              Foundry server URL     (env: FOUNDRY_URL) — seeded once.
  --api-key <fnd_...>      Agent API key         (env: FOUNDRY_API_KEY) — seeded once.
  --dsh-profile <name>     dsh profile to install the Foundry bundle into
                           (env: FOUNDRY_DSH_PROFILE). Required for dsh in a
                           non-interactive run; prompted on a TTY.
  --hermes-cwd <path>      Repository the Hermes gateway serves (terminal.cwd).
                           Default: the git repository you run this in
                           (confirmed on a TTY).
  --daemon-wake <a,b>      Enable daemon auto-waking for these selected agents
                           (repeatable). Wakeable agents (claude/codex/kiro) default
                           to NOT woken; this opts specific ones in. On a TTY you are
                           prompted per agent instead.
  --daemon-wake-all        Enable daemon auto-waking for every selected wakeable agent.
  --daemon-autostart       Install & enable the daemon boot service (Linux systemd /
                           macOS launchd) in a non-interactive run. Ignored where
                           auto-start is unsupported (e.g. Windows). In an
                           interactive TTY run the daemon-setup step prompts instead
                           (default: No).
  --no-linger              Linux: do NOT enable systemd lingering for the daemon
                           service. By default installing (or re-running with the
                           service already installed) enables lingering, without
                           any auth prompt, so the daemon survives logout and
                           starts at boot.
  -y, --yes                Accept confirmation prompts, including refreshing
                           installed plugins to latest (implied when non-TTY).
  -h, --help               Show this help message.

NON-INTERACTIVE
  When stdin/stdout is not a TTY, you MUST pass --agents or --all — the command
  will not guess which agents to configure and aborts otherwise. The daemon boot service is
  installed non-interactively ONLY when you pass --daemon-autostart; otherwise the
  daemon config is written and you start it yourself with 'foundry daemon'.
  With an explicit selection, --yes and non-TTY runs refresh selected installed
  plugins to their latest available versions without prompting.

SCOPE
  This installs the plugin SURFACE, seeds credentials into the daemon config, and
  optionally configures + auto-starts the local daemon. Live MCP tools for each
  agent arrive with a sibling feature (the 'foundry mcp' proxy). The legacy
  install-*.sh scripts are left untouched.

EXAMPLES
  foundry agents add
  foundry agents add --all --yes
  foundry agents add --agents claude,codex --url https://foundry.example.com --api-key fnd_xxx --yes
  foundry agents add --all --yes --daemon-autostart
`;
}
