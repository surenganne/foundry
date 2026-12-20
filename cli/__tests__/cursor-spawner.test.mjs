// cli/__tests__/cursor-spawner.test.mjs
// Headless `cursor-agent -p --output-format stream-json` wake: argv (trust flags,
// --resume, prompt after `--`), chat-id capture + persistence, message forwarding,
// result/exit failure classification, missing-binary and spawn-failure handling,
// and the backend selection / registry wiring.
import { describe, it, expect, vi } from "vitest";
import { EventEmitter } from "node:events";
import { backendSessionKey } from "../backend-session-identity.mjs";
import { CursorSpawner, buildCursorArgs, cursorTrustFlags, resolveCursorPath } from "../cursor-spawner.mjs";
import { selectSpawner } from "../spawner-select.mjs";
import { findAgentCli } from "../agent-cli-probe.mjs";
import { KNOWN_AGENTS, backendCli, backendClientType } from "../daemon-agent.mjs";
import { validateAgentCliConfig } from "../agent-cli-config.mjs";

const ANCHOR = "11111111-1111-4111-8111-111111111111";
const CHAT = "540019be-35ec-4740-8880-a6c83f172646";
const AGENT = "agent-1";

function makeFakeChild() {
  const child = new EventEmitter();
  child.stdout = new EventEmitter();
  child.stdout.setEncoding = () => {};
  child.stderr = new EventEmitter();
  child.stderr.setEncoding = () => {};
  child.pid = 4242;
  return child;
}
const frame = (o) => `${JSON.stringify(o)}\n`;
const finish = (child, code = 0) => { child.emit("exit", code, null); child.emit("close", code, null); };

function start(opts = {}, params = {}) {
  const child = makeFakeChild();
  const spawnImpl = vi.fn(() => child);
  const sessions = new Map(opts.sessions ?? []);
  const spawner = new CursorSpawner({
    cursorPath: "/fake/cursor-agent", spawnImpl, creds: { agentUuid: AGENT, url: "http://f", apiKey: "fnd_test" },
    env: { HOME: "/home/x" }, getSessionIdFn: (k) => sessions.get(k) ?? null, setSessionIdFn: (k, v) => sessions.set(k, v),
    ...opts.spawner,
  });
  const onMessage = vi.fn();
  const pending = spawner.wake({ prompt: "do the task", sessionId: ANCHOR, cwd: "/repo", onMessage, ...params });
  return { child, spawnImpl, sessions, onMessage, pending };
}

describe("buildCursorArgs / cursorTrustFlags", () => {
  it("runs print mode with stream-json and puts the prompt last after --", () => {
    expect(buildCursorArgs({ prompt: "-rm hello", permissionMode: "foundry" })).toEqual([
      "-p", "--output-format", "stream-json", "--trust", "--approve-mcps", "--", "-rm hello",
    ]);
  });
  it("adds --force only in yolo mode and --resume for a known chat", () => {
    expect(cursorTrustFlags("foundry")).not.toContain("--force");
    expect(cursorTrustFlags("yolo")).toContain("--force");
    const args = buildCursorArgs({ prompt: "p", sessionId: CHAT, permissionMode: "yolo", extraArgs: ["--model", "gpt-5"] });
    expect(args.slice(args.indexOf("--resume"), args.indexOf("--resume") + 2)).toEqual(["--resume", CHAT]);
    expect(args.indexOf("--model")).toBeLessThan(args.indexOf("--"));
    expect(args.at(-1)).toBe("p");
  });
});

describe("resolveCursorPath", () => {
  it("honours FOUNDRY_CURSOR_PATH, then PATH, else null", () => {
    const isFile = (p) => p === "/opt/c/cursor-agent" || p === "/usr/bin/cursor-agent";
    expect(resolveCursorPath({ env: { FOUNDRY_CURSOR_PATH: "/opt/c/cursor-agent", PATH: "/usr/bin" }, platform: "linux", isFile })).toBe("/opt/c/cursor-agent");
    expect(resolveCursorPath({ env: { PATH: "/bin:/usr/bin" }, platform: "linux", isFile })).toBe("/usr/bin/cursor-agent");
    expect(resolveCursorPath({ env: { PATH: "/bin" }, platform: "linux", isFile })).toBeNull();
  });
});

describe("CursorSpawner.wake", () => {
  it("starts a new chat, forwards user/assistant frames, records the chat id and keeps secrets out of argv", async () => {
    const { child, spawnImpl, sessions, onMessage, pending } = start();
    const [, argv, spawnOpts] = spawnImpl.mock.calls[0];
    expect(argv).not.toContain("--resume");
    expect(argv.join(" ")).not.toContain("fnd_test");
    expect(spawnOpts.env.FOUNDRY_API_KEY).toBe("fnd_test");
    expect(spawnOpts.stdio[0]).toBe("ignore");
    expect(spawnOpts.cwd).toBe("/repo");

    child.stdout.emit("data", frame({ type: "system", subtype: "init", session_id: CHAT }));
    // a frame split across two chunks must still parse
    const asst = frame({ type: "assistant", message: { role: "assistant", content: [{ type: "text", text: "done" }] }, session_id: CHAT });
    child.stdout.emit("data", asst.slice(0, 20));
    child.stdout.emit("data", asst.slice(20));
    child.stdout.emit("data", "not json\n");
    child.stdout.emit("data", frame({ type: "result", subtype: "success", is_error: false, result: "done", session_id: CHAT }));
    finish(child, 0);
    const result = await pending;

    expect(result).toMatchObject({ exitCode: 0, isNew: true, backendSessionId: CHAT, sessionId: CHAT });
    expect(result.wakeError).toBeUndefined();
    expect(onMessage).toHaveBeenCalledTimes(1);
    expect(onMessage.mock.calls[0][0].type).toBe("assistant");
    expect(sessions.get(backendSessionKey(ANCHOR, AGENT))).toBe(CHAT);
  });

  it("resumes the recorded chat on the next wake", async () => {
    const key = backendSessionKey(ANCHOR, AGENT);
    const { child, spawnImpl, pending } = start({ sessions: [[key, CHAT]] });
    const argv = spawnImpl.mock.calls[0][1];
    expect(argv.slice(argv.indexOf("--resume"), argv.indexOf("--resume") + 2)).toEqual(["--resume", CHAT]);
    child.stdout.emit("data", frame({ type: "result", subtype: "success", is_error: false, session_id: CHAT }));
    finish(child, 0);
    expect(await pending).toMatchObject({ isNew: false, backendSessionId: CHAT, exitCode: 0 });
  });

  it("reports an error result as a failed wake even when the process exits 0", async () => {
    const { child, pending } = start();
    child.stdout.emit("data", frame({ type: "result", subtype: "error", is_error: true, result: "Authentication required", session_id: CHAT }));
    finish(child, 0);
    const result = await pending;
    expect(result.exitCode).toBe(1);
    expect(result.wakeError).toMatchObject({ source: "cursor", kind: "execution" });
    expect(result.wakeError.message).toContain("Authentication required");
  });

  it("surfaces a logged-out run (non-zero exit, stderr only) with the stderr tail", async () => {
    const { child, pending } = start();
    child.stderr.emit("data", "Not logged in\n");
    finish(child, 1);
    const result = await pending;
    expect(result.exitCode).toBe(1);
    expect(result.wakeError).toMatchObject({ source: "cursor" });
    expect(result.wakeError.details).toContain("Not logged in");
  });

  it("treats a clean exit with no result frame as a protocol failure", async () => {
    const { child, pending } = start();
    finish(child, 0);
    const result = await pending;
    expect(result.exitCode).toBe(1);
    expect(result.wakeError.kind).toBe("protocol");
  });

  it("never throws: a missing binary and a spawn failure both resolve with a startup wakeError", async () => {
    const missing = new CursorSpawner({ resolveCursorPathFn: () => null, getSessionIdFn: () => null, env: {} });
    const a = await missing.wake({ prompt: "p", sessionId: ANCHOR });
    expect(a.exitCode).toBeNull();
    expect(a.wakeError).toMatchObject({ source: "cursor", kind: "startup" });

    const boom = new CursorSpawner({ cursorPath: "/fake", spawnImpl: () => { throw new Error("EACCES"); }, getSessionIdFn: () => null, env: {} });
    const b = await boom.wake({ prompt: "p", sessionId: ANCHOR });
    expect(b.wakeError).toMatchObject({ source: "cursor", kind: "startup" });
  });
});

describe("cursor backend wiring", () => {
  it("is a known agent, selects CursorSpawner (never the claude default), and reports client type cursor", () => {
    expect(KNOWN_AGENTS).toContain("cursor");
    expect(selectSpawner("cursor", {})).toBeInstanceOf(CursorSpawner);
    expect(backendClientType("cursor")).toBe("cursor");
    expect(backendCli("cursor")).toEqual({ name: "cursor-agent", envVar: "FOUNDRY_CURSOR_PATH" });
  });
  it("probes the cursor executable through the injectable resolver", () => {
    const resolveCursorPathStub = vi.fn(() => "/x/cursor-agent");
    expect(findAgentCli("cursor", {}, { resolveCursorPath: resolveCursorPathStub })).toBe("/x/cursor-agent");
  });
  it("rejects operator args that fight managed controls but allows --model", () => {
    expect(() => validateAgentCliConfig({ args: ["--model", "gpt-5"] }, "cursor")).not.toThrow();
    expect(() => validateAgentCliConfig({ args: ["--force"] }, "cursor")).toThrow();
    expect(() => validateAgentCliConfig({ args: ["--output-format=json"] }, "cursor")).toThrow();
  });
});
