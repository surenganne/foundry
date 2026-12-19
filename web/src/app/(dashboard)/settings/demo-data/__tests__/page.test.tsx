// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { authFetch, success, translate } = vi.hoisted(() => ({
  authFetch: vi.fn(),
  success: vi.fn(),
  translate: (key: string) => key, // stable identity, like next-intl's t
}));
vi.mock("@/lib/auth-client", () => ({ authFetch }));
vi.mock("next-intl", () => ({ useTranslations: () => translate }));
const refresh = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh }) }));
vi.mock("sonner", () => ({ toast: { success } }));
import DemoDataPage from "../page";

const admin = { user: { authType: "local", workspaceAdmin: true }, company: { localAuthEnabled: true } };
const counts = { projectGroups: 2, projects: 5, ideas: 20, tasks: 18 };
const ok = (data: unknown) => new Response(JSON.stringify({ success: true, data }));
const fail = () => new Response(JSON.stringify({ success: false, error: { code: "X", message: "x" } }), { status: 500 });

function setup(opts: { enabled?: boolean; auth?: unknown; post?: () => Response } = {}) {
  authFetch.mockImplementation(async (url: string, init?: RequestInit) => {
    if (url === "/api/auth/me") return ok(opts.auth ?? admin);
    if (init?.method === "POST") return opts.post ? opts.post() : ok({ enabled: true, counts });
    if (init?.method === "DELETE") return ok({ enabled: false, counts });
    return ok({ enabled: opts.enabled ?? false, counts });
  });
  render(<DemoDataPage />);
  return userEvent.setup();
}
const writes = () => authFetch.mock.calls.filter(([, init]) => init?.method);

beforeEach(() => {
  authFetch.mockReset();
  success.mockReset();
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  Element.prototype.hasPointerCapture = vi.fn().mockReturnValue(false);
  Element.prototype.setPointerCapture = vi.fn();
  Element.prototype.releasePointerCapture = vi.fn();
  Element.prototype.scrollIntoView = vi.fn();
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("demo data settings", () => {
  it("shows Off with the counts that will be added", async () => {
    setup();
    expect(await screen.findByTestId("demo-status")).toHaveTextContent("off");
    expect(screen.getByText("counts.projects").nextSibling).toHaveTextContent("5");
    expect(screen.getByRole("button", { name: "enable" })).toBeEnabled();
  });

  it("shows On when enabled", async () => {
    setup({ enabled: true });
    expect(await screen.findByTestId("demo-status")).toHaveTextContent("on");
    expect(screen.getByRole("button", { name: "disable" })).toBeInTheDocument();
  });

  it("enable posts once and reports success", async () => {
    const user = setup();
    await user.click(await screen.findByRole("button", { name: "enable" }));
    await waitFor(() => expect(success).toHaveBeenCalledWith("enabled"));
    expect(writes()).toHaveLength(1);
    expect(writes()[0]).toEqual(["/api/demo-data", { method: "POST" }]);
    expect(screen.getByTestId("demo-status")).toHaveTextContent("on");
  });

  it("disable is gated behind a confirm dialog", async () => {
    const user = setup({ enabled: true });
    await user.click(await screen.findByRole("button", { name: "disable" }));
    await screen.findByRole("dialog");
    expect(writes()).toHaveLength(0);
    await user.click(screen.getByRole("button", { name: "confirmCancel" }));
    expect(writes()).toHaveLength(0);
    await user.click(screen.getByRole("button", { name: "disable" }));
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
    await user.click(await screen.findByRole("button", { name: "confirmAction" }));
    await waitFor(() => expect(success).toHaveBeenCalledWith("disabled"));
    expect(writes()).toEqual([["/api/demo-data", { method: "DELETE" }]]);
    expect(screen.getByTestId("demo-status")).toHaveTextContent("off");
  });

  it("shows an error and keeps the state when enabling fails", async () => {
    const user = setup({ post: fail });
    await user.click(await screen.findByRole("button", { name: "enable" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("actionFailed");
    expect(screen.getByTestId("demo-status")).toHaveTextContent("off");
  });

  it("offers a retry when the status cannot be loaded", async () => {
    authFetch.mockImplementation(async (url: string) => (url === "/api/auth/me" ? ok(admin) : fail()));
    render(<DemoDataPage />);
    const user = userEvent.setup();
    expect(await screen.findByRole("alert")).toHaveTextContent("loadFailed");
    await user.click(screen.getByRole("button", { name: "retry" }));
    await waitFor(() => expect(authFetch.mock.calls.filter(([u]) => u === "/api/demo-data")).toHaveLength(2));
  });

  it("is hidden from non-admins and never calls the demo endpoint", async () => {
    setup({ auth: { user: { authType: "local", workspaceAdmin: false }, company: { localAuthEnabled: true } } });
    expect(await screen.findByText("deniedTitle")).toBeInTheDocument();
    expect(authFetch.mock.calls.some(([u]) => u === "/api/demo-data")).toBe(false);
  });
});
