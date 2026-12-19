// @vitest-environment jsdom
import React from "react";
import { describe, it, expect, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import "@testing-library/jest-dom/vitest";

let pathname = "/projects/p1/tasks";
vi.mock("next/navigation", () => ({ usePathname: () => pathname }));
vi.mock("next-intl", () => ({ useTranslations: () => (key: string) => key }));
vi.mock("@/components/project-lock-indicator", () => ({
  ProjectLockIndicator: ({ visibility }: { visibility?: string }) =>
    visibility === "private" ? <span data-testid="lock" /> : null,
}));

import { ProjectHeader } from "../project-header";

const renderAt = (p: string, visibility = "public") => {
  pathname = p;
  return render(<ProjectHeader projectUuid="p1" name="Alpha" visibility={visibility} />);
};

describe("ProjectHeader", () => {
  it("marks the section matching the pathname as current", () => {
    renderAt("/projects/p1/tasks");
    expect(screen.getByRole("link", { name: "nav.tasks" })).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("link", { name: "nav.graph" })).not.toHaveAttribute("aria-current");
  });

  it("keeps Proposals active on nested routes and links Settings", () => {
    renderAt("/projects/p1/proposals/abc");
    expect(screen.getByRole("link", { name: "nav.proposals" })).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("link", { name: "nav.settings" })).toHaveAttribute("href", "/projects/p1/settings");
  });

  it("shows name and lock only (no back link; the sidebar owns that) for private projects", () => {
    renderAt("/projects/p1/dashboard", "private");
    expect(screen.getByText("Alpha")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "nav.backToProjects" })).toBeNull();
    expect(screen.getByTestId("lock")).toBeInTheDocument();
  });
});
