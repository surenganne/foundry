// @vitest-environment jsdom

import React from "react";
import { render, screen, waitFor, fireEvent } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { DaemonStatusPanel, buildRestartCommand } from "../daemon-status-panel";
import type { ConnectionView } from "../types";

const mockAuthFetch = vi.fn();
const refresh = vi.fn();
const toastError = vi.fn();
vi.mock("@/lib/auth-client", () => ({ authFetch: (...a: unknown[]) => mockAuthFetch(...a) }));
vi.mock("@/contexts/agent-presence-context", () => ({
  useAgentPresence: () => ({ refreshConnections: refresh }),
}));
vi.mock("sonner", () => ({ toast: { error: (m: string) => toastError(m), success: vi.fn() } }));
vi.mock("next-intl", () => ({
  useTranslations: () => (key: string, v?: Record<string, string>) =>
    v?.mode ? `${key}:${v.mode}` : key,
}));

const conn = (o: Partial<ConnectionView> = {}): ConnectionView => ({
  uuid: "c1", agentUuid: "a1", agentName: "A", ownerUuid: null, clientType: "claude_code",
  clientVersion: null, host: "h", cwd: "/w/x", startedAt: null, status: "online",
  effectiveStatus: "online", connectedAt: "", lastSeenAt: "", disconnectedAt: null, ...o,
});
const body = () => JSON.parse((mockAuthFetch.mock.calls[0][1] as RequestInit).body as string);

beforeEach(() => {
  vi.clearAllMocks();
});

describe("DaemonStatusPanel", () => {
  it("builds restart commands", () => {
    expect(buildRestartCommand({ clientType: "claude_code", cwd: "/w/x" })).toBe(
      "cd /w/x && foundry daemon -d --agent claude-code",
    );
    expect(buildRestartCommand({ clientType: "cursor", cwd: null })).toBe(
      "foundry daemon -d --agent cursor",
    );
    expect(buildRestartCommand({ clientType: "weird", cwd: null })).toBe("foundry daemon -d");
  });

  it("offline shows help command and external guide link; no pause button", () => {
    render(<DaemonStatusPanel connection={conn({ effectiveStatus: "offline", cwd: null, clientType: "codex" })} />);
    expect(screen.getByText("foundry daemon -d --agent codex")).toBeTruthy();
    const link = screen.getByRole("link", { name: "offlineHelpGuide" });
    expect(link.getAttribute("target")).toBe("_blank");
    expect(link.getAttribute("rel")).toBe("noopener noreferrer");
    expect(screen.queryByRole("button", { name: "pause" })).toBeNull();
  });

  it("renders launch mode and paused badge; missing fields do not crash", () => {
    const { rerender } = render(<DaemonStatusPanel connection={conn({ launchMode: "service", paused: true })} />);
    expect(screen.getByText("runsAs:launchModeService")).toBeTruthy();
    expect(screen.getByText("pausedBadge")).toBeTruthy();
    rerender(<DaemonStatusPanel connection={conn()} />);
    expect(screen.queryByText(/runsAs/)).toBeNull();
    expect(screen.queryByText("pausedBadge")).toBeNull();
  });

  it("pause posts the control body, flips optimistically, then refreshes", async () => {
    mockAuthFetch.mockResolvedValue({ ok: true, status: 200 });
    render(<DaemonStatusPanel connection={conn()} />);
    fireEvent.click(screen.getByRole("button", { name: "pause" }));
    expect(screen.getByText("pausedBadge")).toBeTruthy();
    await waitFor(() => expect(refresh).toHaveBeenCalled());
    expect(mockAuthFetch.mock.calls[0][0]).toBe("/api/daemon/control");
    expect(body()).toEqual({ command: "pause", targetConnectionUuid: "c1" });
  });

  it("resume sends unpause", async () => {
    mockAuthFetch.mockResolvedValue({ ok: true, status: 200 });
    render(<DaemonStatusPanel connection={conn({ paused: true })} />);
    fireEvent.click(screen.getByRole("button", { name: "resume" }));
    await waitFor(() => expect(refresh).toHaveBeenCalled());
    expect(body().command).toBe("unpause");
  });

  it.each([[409, "controlOffline"], [403, "controlForbidden"]])("reverts and toasts on %i", async (status, msg) => {
    mockAuthFetch.mockResolvedValue({ ok: false, status });
    render(<DaemonStatusPanel connection={conn()} />);
    fireEvent.click(screen.getByRole("button", { name: "pause" }));
    await waitFor(() => expect(toastError).toHaveBeenCalledWith(msg));
    expect(screen.queryByText("pausedBadge")).toBeNull();
  });
});
