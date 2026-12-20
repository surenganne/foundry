// Daemon status visibility + pause/resume: launchMode, paused heartbeat, wake-queue pause
// gate, and pause/unpause control commands.
import { describe, it, expect, vi } from "vitest";
import { detectLaunchMode, DETACHED_ENV } from "../daemon.mjs";
import {
  SERVICE_ENV,
  renderSystemdUnit,
  renderLaunchdPlist,
} from "../daemon-service.mjs";
import { SseListener } from "../sse-listener.mjs";
import { createDaemonRestClient } from "../daemon-rest-client.mjs";
import { WakeQueue } from "../wake-queue.mjs";
import { createControlHandler } from "../control-handler.mjs";

const silent = { info() {}, warn() {}, error() {} };
const tick = () => new Promise((r) => setTimeout(r, 0));

describe("launchMode detection", () => {
  it("service / background / foreground", () => {
    expect(detectLaunchMode({ [SERVICE_ENV]: "1" })).toBe("service");
    expect(detectLaunchMode({ [DETACHED_ENV]: "1" })).toBe("background");
    expect(detectLaunchMode({})).toBe("foreground");
    expect(detectLaunchMode({ [SERVICE_ENV]: "1", [DETACHED_ENV]: "1" })).toBe("service");
  });

  it("generated systemd unit and launchd plist set the service marker", () => {
    const spec = {
      nodePath: "/usr/bin/node", scriptPath: "/x/foundry.mjs", workingDir: "/w",
      home: "/h", path: "/bin", logPath: "/l",
    };
    expect(renderSystemdUnit(spec)).toMatch(new RegExp(`^Environment=${SERVICE_ENV}=1$`, "m"));
    expect(renderLaunchdPlist(spec)).toContain(`<key>${SERVICE_ENV}</key>`);
  });

  it("register request carries launchMode only when given", async () => {
    const make = (o) => {
      const fetchImpl = vi.fn(async () => ({ ok: true, status: 200, body: { getReader: () => ({ read: async () => ({ done: true }) }) } }));
      const l = new SseListener({ url: "https://f.example", apiKey: "fnd_x", logger: silent, fetchImpl, ...o });
      return l.endpoint;
    };
    expect(new URL(make({ launchMode: "service" })).searchParams.get("launchMode")).toBe("service");
    expect(new URL(make({})).searchParams.has("launchMode")).toBe(false);
  });
});

describe("heartbeat paused", () => {
  it("rest client includes paused on every heartbeat", async () => {
    const fetchImpl = vi.fn(async () => ({ ok: true, status: 200, json: async () => ({}), text: async () => "{}" }));
    const client = createDaemonRestClient({ url: "https://f.example", apiKey: "fnd_x", getConnectionUuid: () => "c", logger: silent, fetchImpl });
    await client.heartbeat({ connectionUuid: "c", connectedAt: "g", paused: true });
    await client.heartbeat({ connectionUuid: "c", connectedAt: "g", paused: false });
    expect(fetchImpl.mock.calls.map(([, i]) => JSON.parse(i.body).paused)).toEqual([true, false]);
  });

  it("sendHeartbeat acks the active registration, no-op before registration", async () => {
    const ack = vi.fn(async () => ({ ok: true }));
    const l = new SseListener({ url: "https://f.example", apiKey: "fnd_x", logger: silent, acknowledgeHeartbeat: ack });
    l.sendHeartbeat();
    await tick();
    expect(ack).not.toHaveBeenCalled();
    l.activeRegistration = { connectionUuid: "c", connectedAt: "g" };
    l.sendHeartbeat();
    await tick();
    expect(ack).toHaveBeenCalledWith({ connectionUuid: "c", connectedAt: "g" });
  });
});

describe("WakeQueue pause gate", () => {
  it("holds new work while paused, releases in order on unpause, never interrupts running", async () => {
    const ran = [];
    let release;
    const q = new WakeQueue({
      logger: silent,
      runBatch: async (key, items) => {
        ran.push(...items.map((i) => i.n));
        if (items[0].n === 0) await new Promise((r) => (release = r));
      },
    });
    q.enqueue("a", { n: 0 });
    await tick();
    q.setPaused(true);
    q.enqueue("b", { n: 1 });
    q.enqueue("c", { n: 2 });
    await tick();
    expect(ran).toEqual([0]); // running child untouched, new ones held
    release();
    await tick();
    expect(ran).toEqual([0]);
    q.setPaused(false);
    await tick();
    expect(ran).toEqual([0, 1, 2]);
  });
});

describe("control-handler pause/unpause", () => {
  const CONN = "conn-1";
  const mk = (extra = {}) => {
    const setPaused = vi.fn();
    const interrupted = vi.fn();
    const killer = vi.fn(async () => ({}));
    const waker = {
      executions: new Map([["task:t1", { entityType: "task", entityUuid: "t1", status: "running", child: { pid: 1 } }]]),
      markInterrupting: interrupted,
    };
    const onControl = createControlHandler({ waker, getConnectionUuid: () => CONN, killer, setPaused, logger: silent, ...extra });
    return { onControl, setPaused, killer };
  };

  it("applies pause and unpause for our connection", () => {
    const { onControl, setPaused } = mk();
    onControl({ type: "control", command: "pause", targetConnectionUuid: CONN });
    onControl({ type: "control", command: "unpause", targetConnectionUuid: CONN });
    expect(setPaused.mock.calls).toEqual([[true], [false]]);
  });

  it("ignores a foreign connection uuid", () => {
    const { onControl, setPaused } = mk();
    onControl({ type: "control", command: "pause", targetConnectionUuid: "other" });
    expect(setPaused).not.toHaveBeenCalled();
  });

  it("interrupt still works (handler is independent of the pause gate)", async () => {
    const { onControl, killer } = mk();
    onControl({ type: "control", command: "pause", targetConnectionUuid: CONN });
    onControl({ type: "control", command: "interrupt", targetConnectionUuid: CONN, entityType: "task", entityUuid: "t1" });
    await tick();
    expect(killer).toHaveBeenCalled();
  });
});
