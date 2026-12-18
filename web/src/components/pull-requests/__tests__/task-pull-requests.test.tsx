// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { authFetch, translate } = vi.hoisted(() => ({
  authFetch: vi.fn(),
  translate: (key: string, values?: Record<string, unknown>) => key + (values ? ` ${Object.values(values).join(" ")}` : ""),
}));
vi.mock("@/lib/auth-client", () => ({ authFetch }));
vi.mock("next-intl", () => ({ useTranslations: () => translate }));
import { TaskPullRequests } from "../task-pull-requests";

const pr = {
  uuid: "p1", taskUuid: "t1", repo: "acme/web", number: 7, title: "Add thing", state: "open", merged: false, draft: true,
  checks: "failing", reviews: "changes_requested", url: "https://github.com/acme/web/pull/7", headBranch: "x", authorLogin: "octo",
};
const reply = (data: unknown, status = 200) => new Response(JSON.stringify({ success: status < 400, data }), { status });
const calls = () => authFetch.mock.calls.map(([path, init]) => `${init?.method ?? "GET"} ${path}`);

beforeEach(() => authFetch.mockReset());
afterEach(cleanup);

describe("TaskPullRequests", () => {
  it("lists PRs with state and checks badges and only http(s) links", async () => {
    authFetch.mockResolvedValue(reply([pr, { ...pr, uuid: "p2", number: 8, merged: true, state: "closed", checks: "passing", reviews: "none", url: "javascript:alert(1)" }]));
    render(<TaskPullRequests taskUuid="t1" canEdit={false} />);
    const anchor = await screen.findByRole("link", { name: /acme\/web 7/ });
    expect(anchor).toHaveAttribute("href", "https://github.com/acme/web/pull/7");
    expect(anchor).toHaveAttribute("rel", "noopener noreferrer");
    expect(screen.getAllByRole("link")).toHaveLength(1); // the javascript: URL is not a link
    expect(screen.getByText("acme/web#8")).toBeInTheDocument();
    expect(screen.getByText("state.merged")).toBeInTheDocument();
    expect(screen.getByText("state.draft")).toBeInTheDocument();
    expect(screen.getByText("checks.failing")).toBeInTheDocument();
    expect(screen.getByText("reviews.changes_requested")).toBeInTheDocument();
    expect(screen.queryByText("reviews.none")).toBeNull(); // no verdict, no badge
    expect(screen.queryByRole("textbox")).toBeNull(); // read-only users get no controls
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("links by URL (Enter respects IME), refreshes and unlinks", async () => {
    authFetch.mockResolvedValueOnce(reply([]));
    render(<TaskPullRequests taskUuid="t1" canEdit />);
    await waitFor(() => expect(screen.getByText("empty")).toBeInTheDocument());
    const input = screen.getByRole("textbox");
    fireEvent.change(input, { target: { value: "https://github.com/acme/web/pull/7" } });

    authFetch.mockResolvedValueOnce(reply(pr, 201)).mockResolvedValueOnce(reply([pr]));
    fireEvent.keyDown(input, { key: "Enter", isComposing: true, keyCode: 229 }); // IME confirm: must not submit
    expect(authFetch).toHaveBeenCalledTimes(1);
    fireEvent.keyDown(input, { key: "Enter" });
    await screen.findByText("acme/web#7");
    expect(calls()).toContain("POST /api/tasks/t1/pull-requests");
    expect(JSON.parse(authFetch.mock.calls[1][1].body)).toEqual({ url: "https://github.com/acme/web/pull/7" });
    expect(input).toHaveValue("");

    authFetch.mockResolvedValueOnce(reply({ items: [{ ...pr, merged: true, state: "closed" }], failed: 0 }));
    fireEvent.click(screen.getByRole("button", { name: /refresh/ }));
    await screen.findByText("state.merged");
    expect(calls()).toContain("POST /api/tasks/t1/pull-requests/refresh");

    authFetch.mockResolvedValueOnce(reply({ deleted: true }));
    fireEvent.click(screen.getByRole("button", { name: /unlinkNamed/ }));
    await waitFor(() => expect(screen.queryByText("acme/web#7")).toBeNull());
    expect(calls()).toContain("DELETE /api/tasks/t1/pull-requests/p1");
  });

  it("shows the server's message when linking fails", async () => {
    authFetch.mockResolvedValueOnce(reply([]));
    render(<TaskPullRequests taskUuid="t1" canEdit />);
    await waitFor(() => expect(screen.getByText("empty")).toBeInTheDocument());
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "https://github.com/acme/web/pull/9" } });
    authFetch.mockResolvedValueOnce(new Response(JSON.stringify({ success: false, error: { message: "Pull request not found" } }), { status: 404 }));
    fireEvent.click(screen.getByRole("button", { name: "add" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Pull request not found");
  });
});
