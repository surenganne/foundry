// cli/cursor-spawner.mjs
// Headless Cursor Agent spawner — the `cursor` counterpart to KiroSpawner /
// ClaudeSpawner, satisfying the SAME backend-agnostic Spawner.wake(...) contract so
// the daemon's wake pipeline (queue, waker, reporters) stays backend-neutral.
//
// Interface (cursor-agent --help, 2026.11):
//   • `-p/--print --output-format stream-json` runs one headless turn and prints
//     one JSON object per line. Frames carry `session_id` (the chat id); `user` /
//     `assistant` frames carry `message.content[]`; a final `result` frame carries
//     `is_error`.
//   • `--resume <chatId>` continues a chat. cursor-agent generates the id, so we
//     capture it from the stream and map it by Foundry session anchor.
//   • Headless runs can't answer prompts, so trust is granted upfront:
//     `--trust` + `--approve-mcps` always (the Foundry MCP server must load);
//     `--force` only in yolo mode (shell/file writes). Without it the agent is
//     limited to what it can do unattended — the same "foundry" posture as Kiro.
//   • The CLI has no documented stdin prompt, so the prompt is the final positional
//     argument after `--` (a leading "-" can't be parsed as a flag).
//     shortcut: the prompt is visible in the process list, move to stdin if
//     cursor-agent documents it.
//   • Authentication is cursor-agent's own (`cursor-agent login` / CURSOR_API_KEY);
//     the daemon never handles Cursor credentials. A logged-out run surfaces as a
//     wakeError carrying cursor-agent's stderr.

import { spawn } from "node:child_process";
import { statSync } from "node:fs";
import { win32 as pathWin32, posix as pathPosix } from "node:path";
import { backendSessionKey } from "./backend-session-identity.mjs";
import { safeSpawnError } from "./launch-diagnostics.mjs";
import { validateAgentCliConfig, overlayAgentEnv, getAgentEnv, assertConfiguredShimArgs } from "./agent-cli-config.mjs";
import { resolveSpawnCommand } from "./kiro-spawner.mjs";
import { getSessionId as defaultGetSessionId, setSessionId as defaultSetSessionId } from "./cursor-session-map.mjs";
import { awaitChildSettled } from "./child-exit.mjs";
import { createWakeErrorCollector } from "./wake-error.mjs";

const NOOP_LOGGER = { info() {}, warn() {}, error() {} };

/**
 * @param {"yolo"|"foundry"|undefined} permissionMode
 * @returns {string[]}
 */
export function cursorTrustFlags(permissionMode) {
  const base = ["--trust", "--approve-mcps"];
  return permissionMode === "yolo" ? ["--force", ...base] : base;
}

/**
 * argv for one headless run. `extraArgs` is the operator's validated passthrough;
 * the prompt is always last, after `--`.
 * @param {{ prompt: string, sessionId?: string|null, permissionMode?: "yolo"|"foundry", extraArgs?: string[] }} o
 * @returns {string[]}
 */
export function buildCursorArgs({ prompt, sessionId, permissionMode, extraArgs = [] }) {
  const args = ["-p", "--output-format", "stream-json", ...cursorTrustFlags(permissionMode)];
  if (sessionId) args.push("--resume", sessionId);
  return [...args, ...extraArgs, "--", prompt];
}

/**
 * Resolve the `cursor-agent` executable without a shell. FOUNDRY_CURSOR_PATH wins.
 * @param {{ env?: NodeJS.ProcessEnv, platform?: NodeJS.Platform, isFile?: (p: string) => boolean }} [deps]
 * @returns {string | null}
 */
export function resolveCursorPath(deps = {}) {
  const env = deps.env ?? process.env;
  const platform = deps.platform ?? process.platform;
  const isFile = deps.isFile ?? ((p) => { try { return statSync(p).isFile(); } catch { return false; } });

  const override = getAgentEnv(env, "FOUNDRY_CURSOR_PATH", platform);
  if (override && isFile(override)) return override;

  const isWin = platform === "win32";
  const p = isWin ? pathWin32 : pathPosix;
  const names = isWin ? ["cursor-agent.cmd", "cursor-agent.exe", "cursor-agent"] : ["cursor-agent"];
  const dirs = (getAgentEnv(env, "PATH", platform) || env.Path || "").split(p.delimiter).filter(Boolean);
  for (const dir of dirs) {
    for (const name of names) {
      const candidate = p.join(dir, name);
      if (isFile(candidate)) return candidate;
    }
  }
  return null;
}

/**
 * Pull the human-readable error out of a stream-json `result` frame.
 * @param {any} obj
 * @returns {string}
 */
function resultErrorText(obj) {
  for (const v of [obj?.result, obj?.error, obj?.message]) {
    if (typeof v === "string" && v.trim()) return v.trim();
    if (typeof v?.message === "string" && v.message.trim()) return v.message.trim();
  }
  return "Cursor Agent reported an error";
}

export class CursorSpawner {
  /**
   * @param {{ cursorPath?: string, spawnImpl?: Function, logger?: any, permissionMode?: "foundry"|"yolo",
   *           creds?: { url: string, apiKey: string, agentUuid?: string, agentName?: string }, platform?: NodeJS.Platform,
   *           cliConfig?: any, label?: string, env?: NodeJS.ProcessEnv,
   *           getSessionIdFn?: (k: string) => string|null, setSessionIdFn?: (k: string, id: string) => void,
   *           resolveCursorPathFn?: Function }} [opts]
   */
  constructor(opts = {}) {
    this.wakeErrorSource = "cursor";
    this.sessionDecision = { probeIsAuthoritative: false };
    this.cursorPath = opts.cursorPath ?? null;
    this.spawnImpl = opts.spawnImpl ?? spawn;
    this.logger = opts.logger ?? NOOP_LOGGER;
    this.permissionMode = opts.permissionMode ?? "foundry";
    this.creds = opts.creds ?? null;
    this.platform = opts.platform ?? process.platform;
    this.cliConfig = validateAgentCliConfig(opts.cliConfig, "cursor", opts.label);
    this.env = overlayAgentEnv(opts.env ?? process.env, this.cliConfig.env, this.platform);
    this.getSessionIdFn = opts.getSessionIdFn ?? defaultGetSessionId;
    this.setSessionIdFn = opts.setSessionIdFn ?? defaultSetSessionId;
    this.resolveCursorPathFn = opts.resolveCursorPathFn ?? resolveCursorPath;
  }

  /**
   * @param {{ prompt: string, sessionId: string|null, cwd?: string, onMessage?: (obj: any) => void,
   *           onChild?: (child: import("node:child_process").ChildProcess) => void }} params
   */
  async wake(params) {
    const diagnostics = createWakeErrorCollector({ source: this.wakeErrorSource, env: this.env, creds: this.creds });
    const startupResult = { sessionId: typeof params.sessionId === "string" ? params.sessionId : "", backendSessionId: null, exitCode: null, isNew: true };
    try {
      return await this.#wake(params, diagnostics, startupResult);
    } catch (error) {
      diagnostics.fail(error, "startup");
      return { ...startupResult, wakeError: diagnostics.build() };
    }
  }

  async #wake({ prompt, sessionId, cwd, onMessage, onChild }, diagnostics, startupResult) {
    const anchor = typeof sessionId === "string" ? sessionId : "";
    const sessionKey = backendSessionKey(anchor, this.creds?.agentUuid);
    const runCwd = cwd ?? process.cwd();
    const knownSessionId = (sessionKey && this.getSessionIdFn(sessionKey)) || null;
    const isNew = !knownSessionId;
    startupResult.isNew = isNew;

    const cursorPath = this.cursorPath ?? this.resolveCursorPathFn({ env: this.env, platform: this.platform });
    if (!cursorPath) {
      this.logger.error("[Foundry] cannot locate the `cursor-agent` executable on PATH; skipping wake");
      return { sessionId: anchor, backendSessionId: null, exitCode: null, isNew,
        wakeError: diagnostics.build({ kind: "startup", message: "Cannot locate cursor-agent executable; install Cursor CLI and check PATH (or set FOUNDRY_CURSOR_PATH)" }) };
    }

    assertConfiguredShimArgs(cursorPath, this.cliConfig.args, this.platform);
    const args = buildCursorArgs({ prompt, sessionId: knownSessionId, permissionMode: this.permissionMode, extraArgs: this.cliConfig.args });
    const { command, argv } = resolveSpawnCommand(cursorPath, args, this.platform, this.env);

    // Daemon connection pair for the Foundry MCP server / hooks; never placed in argv.
    const childEnv = { ...this.env, FOUNDRY_DAEMON_HEADLESS: "1" };
    if (this.creds) {
      if (this.creds.url) childEnv.FOUNDRY_URL = this.creds.url;
      if (this.creds.apiKey) childEnv.FOUNDRY_API_KEY = this.creds.apiKey;
      if (this.creds.agentUuid || this.creds.agentName) childEnv.FOUNDRY_AGENT_PROFILE = this.creds.agentUuid || this.creds.agentName;
    }

    return new Promise((resolve) => {
      let child;
      try {
        child = this.spawnImpl(command, argv, {
          cwd: runCwd,
          // stdin ignored: print mode takes the prompt from argv and must never wait on a TTY.
          stdio: ["ignore", "pipe", "pipe"],
          env: childEnv,
          shell: false,
          detached: this.platform !== "win32", // own process group so interrupt can kill the tree
          windowsHide: true,
        });
      } catch (error) {
        this.logger.error(`[Foundry] failed to spawn cursor-agent: ${safeSpawnError(error)}`);
        resolve({ sessionId: anchor, backendSessionId: null, exitCode: null, isNew,
          wakeError: diagnostics.build({ kind: "startup", message: `Cannot spawn cursor-agent: ${safeSpawnError(error)}` }) });
        return;
      }

      diagnostics.observeChild(child);
      if (onChild) {
        try { onChild(child); } catch (err) { this.logger.warn(`[Foundry] onChild handler threw: ${err}`); }
      }

      let observedSessionId = null;
      let sawResult = false;
      let buf = "";
      const onFrame = (line) => {
        const text = line.trim();
        if (!text) return;
        let obj;
        try { obj = JSON.parse(text); } catch { return; } // non-JSON noise (banners)
        if (!obj || typeof obj !== "object") return;
        if (typeof obj.session_id === "string" && obj.session_id) observedSessionId = obj.session_id;
        if (obj.type === "result") {
          sawResult = true;
          if (obj.is_error === true || (typeof obj.subtype === "string" && obj.subtype.startsWith("error"))) {
            diagnostics.fail(resultErrorText(obj), "execution");
          }
          return;
        }
        if ((obj.type === "user" || obj.type === "assistant") && onMessage) {
          try { onMessage(obj); } catch (err) { this.logger.warn(`[Foundry] onMessage handler threw: ${err}`); }
        }
      };

      child.stdout?.setEncoding?.("utf8");
      child.stdout?.on("data", (chunk) => {
        buf += String(chunk);
        let nl;
        while ((nl = buf.indexOf("\n")) !== -1) {
          onFrame(buf.slice(0, nl));
          buf = buf.slice(nl + 1);
        }
      });
      child.stderr?.setEncoding?.("utf8");
      child.stderr?.on("data", (chunk) => {
        diagnostics.appendStderr(chunk);
        const text = String(chunk).trim();
        if (text) this.logger.warn(`[Foundry] cursor-agent stderr: ${text}`);
      });
      child.on("error", (error) => {
        this.logger.error(`[Foundry] cursor-agent process error: ${safeSpawnError(error)}`);
        resolve({ sessionId: knownSessionId || anchor, backendSessionId: knownSessionId, exitCode: null, isNew,
          wakeError: diagnostics.build({ kind: "startup", message: `Cursor Agent process error: ${safeSpawnError(error)}` }) });
      });

      awaitChildSettled(child, { logger: this.logger, label: "cursor-agent" }).then((rawCode) => {
        if (buf) onFrame(buf); // final line without a trailing newline
        if (rawCode === 0 && !sawResult) diagnostics.failFallback("Cursor Agent exited without a result", "protocol");
        const code = rawCode === 0 && diagnostics.hasFailure ? 1 : rawCode;
        if (code !== 0) this.logger.warn(`[Foundry] cursor-agent exited with code ${code}`);
        const backendSessionId = observedSessionId || knownSessionId;
        if (observedSessionId && sessionKey) {
          try { this.setSessionIdFn(sessionKey, observedSessionId); } catch (err) { this.logger.warn(`[Foundry] cursor session record failed (ignored): ${err}`); }
        }
        const result = { sessionId: backendSessionId || anchor, backendSessionId, exitCode: code, isNew };
        if (code !== 0) result.wakeError = diagnostics.build({ exitCode: rawCode });
        resolve(result);
      });
    });
  }
}
