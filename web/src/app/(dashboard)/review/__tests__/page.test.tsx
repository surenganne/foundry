// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const { authFetch, translate } = vi.hoisted(() => ({
  authFetch: vi.fn(),
  translate: (key: string, values?: Record<string, unknown>) => key + (values ? ` ${Object.values(values).join(" ")}` : ""),
}));
vi.mock("@/lib/auth-client", () => ({ authFetch }));
vi.mock("next-intl", () => ({ useTranslations: () => translate }));
import ReviewQueuePage from "../page";

const item = (type: string, uuid: string, title: string) => ({
  type, uuid, title, projectUuid: "p1", projectName: "Proj", waitingSince: "2026-12-01T00:00:00Z",
});

afterEach(() => { cleanup(); authFetch.mockReset(); });

describe("ReviewQueuePage", () => {
  it("links each item to its proposal or task page and shows totals", async () => {
    authFetch.mockResolvedValue(new Response(JSON.stringify({ success: true, data: {
      proposals: [item("proposal", "pr1", "Add login")], tasks: [item("task", "t1", "Verify login")],
      counts: { proposals: 1, tasks: 3 },
    } })));
    render(<ReviewQueuePage />);
    expect((await screen.findByText("Add login")).closest("a")).toHaveAttribute("href", "/projects/p1/proposals/pr1");
    expect(screen.getByText("Verify login").closest("a")).toHaveAttribute("href", "/projects/p1/tasks/t1");
    expect(screen.getByText("showing 1 3")).toBeInTheDocument();
  });

  it("shows an error with retry when the request fails", async () => {
    authFetch.mockResolvedValue(new Response("{}", { status: 500 }));
    render(<ReviewQueuePage />);
    await waitFor(() => expect(screen.getByText("retry")).toBeInTheDocument());
  });
});
