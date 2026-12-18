// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { authFetch, translate } = vi.hoisted(() => ({
  authFetch: vi.fn(),
  translate: (key: string, values?: Record<string, unknown>) => key + (values ? ` ${Object.values(values).join(" ")}` : ""),
}));
vi.mock("@/lib/auth-client", () => ({ authFetch }));
vi.mock("next-intl", () => ({ useTranslations: () => translate }));
import { ProjectIntegrationsTab, StatusMappingEditor } from "../project-integrations-tab";
import type { StatusRowId } from "@/lib/integrations";

const conn = { uuid: "c1", provider: "linear", displayName: "Eng Linear", status: "active", authType: "token", lastSyncAt: null, lastError: null, createdAt: "2026-12-01T00:00:00Z" };
const link = {
  uuid: "l1", connectionUuid: "c1", projectUuid: "p1", externalContainerId: "team1", externalContainerName: "Platform",
  statusMapping: { open: "s1", assigned: "s1", done: "s3" }, pushEnabled: true, pullEnabled: true, syncComments: false,
  importNew: false, enabled: true, webhookRegistered: false, lastPolledAt: null, createdAt: "2026-12-01T00:00:00Z",
};
const statuses = [{ id: "s1", name: "Backlog" }, { id: "s2", name: "Doing" }, { id: "s3", name: "Shipped" }];
const ok = (data: unknown) => new Response(JSON.stringify({ success: true, data }));
const fail = (status: number) => new Response(JSON.stringify({ success: false, error: { code: "X", message: "nope" } }), { status });

function route(over: Record<string, () => Response> = {}, links: unknown[] = [link]) {
  authFetch.mockImplementation(async (url: string, init?: RequestInit) => {
    const key = `${init?.method} ${url.split("?")[0]}`;
    if (over[key]) return over[key]();
    switch (key) {
      case "GET /api/projects/p1/integrations": return ok({ links, webhooksReachable: false });
      case "GET /api/integrations/providers": return ok({ enabled: true, reason: null, webhooksReachable: false, providers: [] });
      case "GET /api/integrations/connections": return ok([conn]);
      case "GET /api/integrations/connections/c1/containers": return ok([{ id: "team1", name: "Platform" }, { id: "team2", name: "Mobile" }]);
      case "GET /api/integrations/connections/c1/containers/team1/statuses":
      case "GET /api/integrations/connections/c1/containers/team2/statuses": return ok(statuses);
      default: return fail(404);
    }
  });
}

beforeEach(() => {
  authFetch.mockReset();
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  Element.prototype.scrollIntoView = vi.fn();
  Element.prototype.hasPointerCapture = vi.fn().mockReturnValue(false);
  Element.prototype.setPointerCapture = vi.fn();
  Element.prototype.releasePointerCapture = vi.fn();
});
afterEach(cleanup);

describe("StatusMappingEditor", () => {
  function Harness({ onChange }: { onChange: (row: StatusRowId, id: string) => void }) {
    const [value, setValue] = useState<Partial<Record<StatusRowId, string>>>({});
    return <StatusMappingEditor statuses={statuses} value={value} onChange={(r, id) => { onChange(r, id); setValue((v) => ({ ...v, [r]: id })); }} />;
  }
  it("renders the four Foundry statuses and reports a selection", async () => {
    const onChange = vi.fn();
    const user = userEvent.setup();
    render(<Harness onChange={onChange} />);
    expect(screen.getAllByRole("combobox")).toHaveLength(4);
    for (const id of ["todo", "in_progress", "to_verify", "done"]) expect(screen.getByText(`statuses.${id}`)).toBeInTheDocument();
    await user.click(screen.getByRole("combobox", { name: "statuses.in_progress" }));
    await user.click(await screen.findByRole("option", { name: "Doing" }));
    expect(onChange).toHaveBeenCalledWith("in_progress", "s2");
    expect(screen.getByRole("combobox", { name: "statuses.in_progress" })).toHaveTextContent("Doing");
  });
});

describe("ProjectIntegrationsTab", () => {
  it("shows the admin-only message on 403", async () => {
    route({ "GET /api/projects/p1/integrations": () => fail(403) });
    render(<ProjectIntegrationsTab projectUuid="p1" />);
    expect(await screen.findByText("adminOnly")).toBeInTheDocument();
  });

  it("shows an error with retry when loading fails", async () => {
    route({ "GET /api/projects/p1/integrations": () => fail(500) });
    render(<ProjectIntegrationsTab projectUuid="p1" />);
    expect(await screen.findByText("loadFailed")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "retry" })).toBeInTheDocument();
  });

  it("shows the empty state and whether polling or a webhook is used", async () => {
    route({}, []);
    const { unmount } = render(<ProjectIntegrationsTab projectUuid="p1" />);
    expect(await screen.findByText("empty")).toBeInTheDocument();
    unmount();
    route({}, [{ ...link, webhookRegistered: true }]);
    render(<ProjectIntegrationsTab projectUuid="p1" />);
    expect(await screen.findByText(/mode.webhook/)).toBeInTheDocument();
  });

  it("explains polling when the server is not publicly reachable", async () => {
    route();
    render(<ProjectIntegrationsTab projectUuid="p1" />);
    expect(await screen.findByText(/mode.pollingUnreachable/)).toBeInTheDocument();
  });

  it("edits a link: defaults for comments/import are off, mapping is sent with To Do on open and assigned", async () => {
    let putBody: Record<string, unknown> | null = null;
    route({
      "PUT /api/projects/p1/integrations": () => ok({ link: { ...link, syncComments: true }, sync: { mode: "polling", reason: "reason text" } }),
    });
    const base = authFetch.getMockImplementation()!;
    authFetch.mockImplementation(async (url: string, init?: RequestInit) => {
      if (init?.method === "PUT") putBody = JSON.parse(init.body as string);
      return base(url, init);
    });
    const user = userEvent.setup();
    render(<ProjectIntegrationsTab projectUuid="p1" />);
    await user.click(await screen.findByRole("button", { name: "edit" }));
    const comments = await screen.findByRole("switch", { name: "form.comments" });
    expect(comments).not.toBeChecked();
    expect(screen.getByRole("switch", { name: "form.importNew" })).not.toBeChecked();
    expect(screen.getByRole("switch", { name: "form.push" })).toBeChecked();
    await waitFor(() => expect(screen.getByRole("combobox", { name: "statuses.todo" })).toHaveTextContent("Backlog"));
    await user.click(comments);
    await user.click(screen.getByRole("combobox", { name: "statuses.in_progress" }));
    await user.click(await screen.findByRole("option", { name: "Doing" }));
    await user.click(screen.getByRole("button", { name: "form.save" }));
    await waitFor(() => expect(putBody).not.toBeNull());
    expect(putBody).toMatchObject({
      connectionUuid: "c1", externalContainerId: "team1", syncComments: true, importNew: false, pushEnabled: true, pullEnabled: true,
      statusMapping: { open: "s1", assigned: "s1", in_progress: "s2", done: "s3" },
    });
    expect(await screen.findByText(/form.saved/)).toHaveTextContent("reason text");
  });

  it("searches containers through the containers endpoint", async () => {
    route({}, []);
    const user = userEvent.setup();
    render(<ProjectIntegrationsTab projectUuid="p1" />);
    await user.click(await screen.findByRole("button", { name: "add" }));
    await user.click(await screen.findByRole("combobox", { name: "form.connection" }));
    await user.click(await screen.findByRole("option", { name: "Eng Linear" }));
    await user.type(await screen.findByLabelText("form.search"), "mob");
    await waitFor(() => expect(authFetch.mock.calls.some(([u]) => u === "/api/integrations/connections/c1/containers?q=mob")).toBe(true));
    expect(screen.getByRole("button", { name: "form.save" })).toBeDisabled();
  });

  it("syncs now and unlinks after confirmation", async () => {
    route({
      "POST /api/projects/p1/integrations/l1/sync": () => ok({ queued: 3, tasks: 5 }),
      "DELETE /api/projects/p1/integrations/l1": () => ok({ deleted: true }),
    });
    const user = userEvent.setup();
    render(<ProjectIntegrationsTab projectUuid="p1" />);
    await user.click(await screen.findByRole("button", { name: "sync.now" }));
    expect(await screen.findByText("sync.done 3 5")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "unlink.button" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(authFetch.mock.calls.some(([, i]) => i?.method === "DELETE")).toBe(false);
    await user.click(within(dialog).getByRole("button", { name: "unlink.confirm" }));
    await waitFor(() => expect(screen.getByText("empty")).toBeInTheDocument());
  });
});
