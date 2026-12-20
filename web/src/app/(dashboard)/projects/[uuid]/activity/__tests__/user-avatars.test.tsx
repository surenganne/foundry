// @vitest-environment jsdom

import React from "react";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { UserAvatarProps } from "@/components/ui/user-avatar";

// Actor names are resolved server-side by GET /projects/{uuid}/activity/feed (covered by backend pytest);
// this page only decides how each actorType is drawn.
const mocks = vi.hoisted(() => ({ apiCall: vi.fn(), access: vi.fn() }));
vi.mock("next-intl/server", () => ({ getTranslations: async () => (key: string) => key }));
vi.mock("@/lib/api-client", () => ({ apiCall: mocks.apiCall }));
vi.mock("../../access-guard", () => ({ requireProjectPageAccess: mocks.access }));
vi.mock("@/components/formatted-date-time", () => ({ FormattedDateTime: () => null }));
vi.mock("@/components/user-identity-avatar", () => ({
  UserIdentityAvatar: ({ userUuid, avatarSeed }: UserAvatarProps) => (
    <span data-testid="human-avatar" data-user={userUuid} data-seed={avatarSeed} />
  ),
}));

import ActivityPage from "../page";

const row = (actorType: string, extra: Record<string, unknown> = {}) => ({
  uuid: `activity-${actorType}`,
  actorUuid: "shared",
  actorType,
  actorName: `${actorType} name`,
  targetType: "task",
  targetUuid: "task",
  action: "created",
  value: null,
  createdAt: new Date().toISOString(),
  ...extra,
});

const renderPage = async (rows: unknown[]) => {
  mocks.apiCall.mockResolvedValue({ ok: true, status: 200, data: rows });
  return render(await ActivityPage({ params: Promise.resolve({ uuid: "project" }) }));
};

afterEach(cleanup);
beforeEach(() => {
  vi.clearAllMocks();
  mocks.access.mockResolvedValue({});
});

describe("activity feed actor rendering", () => {
  it("requests the feed for the project after the access gate", async () => {
    await renderPage([]);
    expect(mocks.access).toHaveBeenCalledWith("project");
    expect(mocks.apiCall).toHaveBeenCalledWith("/projects/project/activity/feed");
  });

  it("draws users with an avatar, agents with a monitor, admins with a settings icon, others as System", async () => {
    const { container } = await renderPage([
      row("user", { actorAvatarSeed: "human-seed" }),
      row("agent"),
      row("super_admin", { actorName: "Admin" }),
      row("system"),
    ]);

    const avatar = screen.getByTestId("human-avatar");
    expect(screen.getAllByTestId("human-avatar")).toHaveLength(1);
    expect(avatar.dataset).toMatchObject({ user: "shared", seed: "human-seed" });
    expect(screen.getByText("user name")).toBeTruthy();
    expect(screen.getByText("agent name")).toBeTruthy();
    expect(screen.getByText("Admin")).toBeTruthy();
    expect(screen.getByText("common.system")).toBeTruthy();
    expect(container.querySelectorAll(".lucide-monitor")).toHaveLength(1);
    // super_admin + system share the settings icon
    expect(container.querySelectorAll(".lucide-settings")).toHaveLength(2);
  });

  it("never hydrates administrator or system actors as workspace users", async () => {
    await renderPage([row("super_admin", { actorName: "Admin" }), row("system")]);
    expect(screen.queryByTestId("human-avatar")).toBeNull();
  });

  it("falls back to common.unknown when the API could not resolve a user or agent name", async () => {
    await renderPage([row("user", { actorName: "" }), row("agent", { actorName: "" })]);
    expect(screen.getAllByText("common.unknown")).toHaveLength(2);
  });

  it("shows a recoverable error with a retry link when the feed cannot be loaded", async () => {
    mocks.apiCall.mockResolvedValue({ ok: false, status: 500, code: "x", message: "boom" });
    render(await ActivityPage({ params: Promise.resolve({ uuid: "project" }) }));
    expect(screen.getByText("activity.loadError")).toBeTruthy();
    expect(screen.getByText("activity.retry").closest("a")?.getAttribute("href")).toBe("/projects/project/activity");
  });
});
