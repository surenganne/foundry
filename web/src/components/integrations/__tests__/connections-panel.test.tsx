// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { authFetch, translate } = vi.hoisted(() => ({
  authFetch: vi.fn(),
  translate: (key: string, values?: Record<string, unknown>) =>
    key + (values ? ` ${Object.values(values).join(" ")}` : ""),
}));
vi.mock("@/lib/auth-client", () => ({ authFetch }));
vi.mock("next-intl", () => ({ useTranslations: () => translate }));
let search = "";
vi.mock("next/navigation", () => ({ useSearchParams: () => new URLSearchParams(search) }));
import { ConnectionsPanel } from "../connections-panel";

const providers = (over: Record<string, unknown> = {}) => ({
  enabled: true, reason: null, webhooksReachable: false,
  providers: [
    { key: "linear", name: "Linear", authModes: ["token", "oauth"], oauthConfigured: true },
    { key: "jira", name: "Jira Cloud", authModes: ["token"], oauthConfigured: false },
  ],
  ...over,
});
const conn = (over: Record<string, unknown> = {}) => ({
  uuid: "c1", provider: "linear", displayName: "Eng Linear", status: "active", authType: "token",
  lastSyncAt: null, lastError: null, createdAt: "2026-12-01T00:00:00Z", ...over,
});
const ok = (data: unknown, status = 200) => new Response(JSON.stringify({ success: true, data }), { status });
const fail = (status: number) => new Response(JSON.stringify({ success: false, error: { code: "X", message: "m" } }), { status });

function route(map: { providers?: Response; connections?: Response; extra?: (url: string, init?: RequestInit) => Response | undefined }) {
  authFetch.mockImplementation(async (url: string, init?: RequestInit) => {
    const extra = map.extra?.(url, init);
    if (extra) return extra;
    if (url === "/api/integrations/providers") return map.providers ?? ok(providers());
    if (url === "/api/integrations/connections" && init?.method === "GET") return map.connections ?? ok([]);
    return fail(404);
  });
}

beforeEach(() => {
  authFetch.mockReset();
  search = "";
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
});
afterEach(cleanup);

describe("ConnectionsPanel", () => {
  it("shows a read-only explanation when the API returns 403", async () => {
    route({ providers: fail(403) });
    render(<ConnectionsPanel />);
    expect(await screen.findByText("readOnly.title")).toBeInTheDocument();
    expect(screen.queryByText("providers.title")).not.toBeInTheDocument();
  });

  it("shows the setup notice instead of the connect UI when the feature is disabled", async () => {
    route({ providers: ok(providers({ enabled: false, reason: "no key" })) });
    render(<ConnectionsPanel />);
    expect(await screen.findByText("disabled.title")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /providers.connectNamed/ })).not.toBeInTheDocument();
  });

  it("lists providers and connections, with the error badge, lastError and retry", async () => {
    const bad = conn({ uuid: "c2", status: "error", lastError: "Token revoked", displayName: "Bad one" });
    route({
      connections: ok([conn(), bad]),
      extra: (url, init) => (url === "/api/integrations/connections/c2/retry" && init?.method === "POST" ? ok(conn({ uuid: "c2", displayName: "Bad one" })) : undefined),
    });
    const user = userEvent.setup();
    render(<ConnectionsPanel />);
    expect(await screen.findByText("Eng Linear")).toBeInTheDocument();
    expect(screen.getByText("connections.status.active")).toBeInTheDocument();
    expect(screen.getByText("connections.status.error")).toBeInTheDocument();
    expect(screen.getByText(/Token revoked/)).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "connections.retry" })).toHaveLength(1);
    await user.click(screen.getByRole("button", { name: "connections.retry" }));
    await waitFor(() => expect(screen.queryByRole("button", { name: "connections.retry" })).not.toBeInTheDocument());
    expect(screen.queryByText(/Token revoked/)).not.toBeInTheDocument();
  });

  it("deletes a connection only after confirmation", async () => {
    route({
      connections: ok([conn()]),
      extra: (url, init) => (url === "/api/integrations/connections/c1" && init?.method === "DELETE" ? ok({ deleted: true }) : undefined),
    });
    const user = userEvent.setup();
    render(<ConnectionsPanel />);
    await user.click(await screen.findByRole("button", { name: /connections.deleteNamed/ }));
    expect(authFetch.mock.calls.some(([, i]) => i?.method === "DELETE")).toBe(false);
    await user.click(await screen.findByRole("button", { name: "connections.deleteConfirm" }));
    await waitFor(() => expect(screen.queryByText("Eng Linear")).not.toBeInTheDocument());
    expect(authFetch.mock.calls.some(([, i]) => i?.method === "DELETE")).toBe(true);
  });

  it("shows the oauth failure banner from the callback redirect", async () => {
    search = "error=oauth_failed";
    route({});
    render(<ConnectionsPanel />);
    expect(await screen.findByText("page.oauthFailed")).toBeInTheDocument();
  });
});

describe("ConnectDialog via the panel", () => {
  async function open(name: RegExp) {
    const user = userEvent.setup();
    render(<ConnectionsPanel />);
    await user.click(await screen.findByRole("button", { name }));
    return { user, dialog: await screen.findByRole("dialog") };
  }

  it("asks for a single token for Linear and gates submit and OAuth on the acknowledgement", async () => {
    route({});
    const { user, dialog } = await open(/connectNamed providerNames.linear/);
    expect(within(dialog).getByLabelText("connect.fields.tokenAccess")).toBeInTheDocument();
    expect(within(dialog).queryByLabelText("connect.fields.siteUrl")).not.toBeInTheDocument();
    for (const item of ["title", "description", "status", "priority", "storyPoints", "criteria", "link"]) {
      expect(within(dialog).getByText(`connect.notice.fields.${item}`)).toBeInTheDocument();
    }
    expect(within(dialog).getByText("connect.notice.never")).toBeInTheDocument();

    await user.type(within(dialog).getByLabelText("connect.fields.tokenAccess"), "tok");
    const submit = within(dialog).getByRole("button", { name: "connect.submit" });
    expect(submit).toBeDisabled();
    expect(within(dialog).queryByRole("link", { name: /connect.oauth/ })).not.toBeInTheDocument();
    await user.click(within(dialog).getByRole("checkbox"));
    expect(submit).toBeEnabled();
    expect(within(dialog).getByRole("link", { name: /connect.oauth/ })).toHaveAttribute("href", "/api/integrations/oauth/linear/start");
  });

  it("asks for site URL, email and token for Jira and offers no OAuth when not configured", async () => {
    route({});
    const { dialog } = await open(/connectNamed providerNames.jira/);
    expect(within(dialog).getByLabelText("connect.fields.siteUrl")).toBeInTheDocument();
    expect(within(dialog).getByLabelText("connect.fields.email")).toBeInTheDocument();
    expect(within(dialog).getByLabelText("connect.fields.token")).toHaveAttribute("type", "password");
    expect(within(dialog).queryByText(/connect.oauth /)).not.toBeInTheDocument();
  });

  it.each([["success", true], ["failure", false]])("leaves no credential in the DOM after submit (%s)", async (_name, succeeds) => {
    const secret = "SECRET-TOKEN-VALUE-123";
    route({
      extra: (url, init) => (url === "/api/integrations/connections" && init?.method === "POST" ? (succeeds ? ok(conn(), 201) : fail(422)) : undefined),
    });
    const { user, dialog } = await open(/connectNamed providerNames.linear/);
    await user.click(within(dialog).getByRole("checkbox"));
    const input = within(dialog).getByLabelText("connect.fields.tokenAccess");
    await user.type(input, secret);
    await user.click(within(dialog).getByRole("button", { name: "connect.submit" }));
    const post = await waitFor(() => {
      const call = authFetch.mock.calls.find(([, i]) => i?.method === "POST");
      expect(call).toBeTruthy();
      return call!;
    });
    expect(JSON.parse(post[1].body)).toEqual({ provider: "linear", credentials: { token: secret } });
    await waitFor(() => expect(document.body.innerHTML).not.toContain(secret));
    if (!succeeds) {
      expect(await screen.findByText("connect.failed")).toBeInTheDocument();
      expect(screen.getByLabelText("connect.fields.tokenAccess")).toHaveValue("");
    } else {
      await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
      expect(await screen.findByText("Eng Linear")).toBeInTheDocument();
    }
  });
});
