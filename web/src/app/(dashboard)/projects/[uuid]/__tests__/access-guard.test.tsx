import { beforeEach, describe, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";

const mocks = vi.hoisted(() => ({
  apiCall: vi.fn(),
  notFound: vi.fn(() => {
    throw new Error("NEXT_NOT_FOUND");
  }),
  redirect: vi.fn((url: string) => {
    throw new Error(`NEXT_REDIRECT:${url}`);
  }),
}));

vi.mock("next/navigation", () => ({ notFound: mocks.notFound, redirect: mocks.redirect, usePathname: () => "/projects/p/dashboard" }));
vi.mock("next-intl", () => ({ useTranslations: () => (key: string) => key }));
vi.mock("@/lib/api-client", () => ({ apiCall: mocks.apiCall }));

import ProjectLayout from "../layout";
import DashboardIdeaRedirect from "../dashboard/[ideaUuid]/page";
import {
  canViewEntityInProject,
  requireEntityInProject,
  requireProjectPageAccess,
} from "../access-guard";

const ME = {
  user: { uuid: "user-1", email: "u@example.test", name: "U", authType: "local", workspaceAdmin: false },
  company: { uuid: "company-1", localAuthEnabled: true },
};
const AUTH = {
  type: "user",
  companyUuid: "company-1",
  actorUuid: "user-1",
  email: "u@example.test",
  name: "U",
  authType: "local",
  workspaceAdmin: false,
  localAuthEnabled: true,
};
const PROJECT = { uuid: "project-1", name: "P1", visibility: "private" };

const ok = (data: unknown) => ({ ok: true, status: 200, data });
const fail = (status: number) => ({ ok: false, status, code: "x", message: "boom" });

/** Route-by-path apiCall stub: /auth/me, /projects/{uuid}, /entity-access/... */
function stub(opts: { me?: unknown; project?: unknown; entity?: unknown }) {
  mocks.apiCall.mockImplementation(async (path: string) => {
    if (path === "/auth/me") return opts.me ?? ok(ME);
    if (path.startsWith("/projects/")) return opts.project;
    if (path.startsWith("/entity-access/")) return opts.entity;
    throw new Error(`unexpected path ${path}`);
  });
}

async function renderLayout(uuid = "project-1") {
  const el = await ProjectLayout({
    children: <p>child-content</p>,
    params: Promise.resolve({ uuid }),
  });
  return renderToStaticMarkup(el);
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe("projects/[uuid] layout", () => {
  it("calls notFound() when the API says 404 or access level is none", async () => {
    stub({ project: fail(404) });
    await expect(renderLayout()).rejects.toThrow("NEXT_NOT_FOUND");
    stub({ project: ok({ ...PROJECT, accessLevel: "none" }) });
    await expect(renderLayout()).rejects.toThrow("NEXT_NOT_FOUND");
  });

  it.each(["editor", "admin"])("renders the project header and children without a banner for level %s", async (level) => {
    stub({ project: ok({ ...PROJECT, accessLevel: level }) });
    const html = await renderLayout();
    expect(html).toContain("<p>child-content</p>");
    expect(html).toContain("projectNav.ariaLabel");
    expect(html).not.toContain("project-read-only-banner");
    expect(mocks.notFound).not.toHaveBeenCalled();
  });

  it("renders children plus the read-only banner for viewers", async () => {
    stub({ project: ok({ ...PROJECT, accessLevel: "viewer" }) });
    const html = await renderLayout();
    expect(html).toContain("<p>child-content</p>");
    expect(html).toContain('data-testid="project-read-only-banner"');
    expect(html).toContain("projectAccess.viewerBanner");
    expect(mocks.notFound).not.toHaveBeenCalled();
  });

  it("redirects unauthenticated users to /login", async () => {
    stub({ me: fail(401), project: fail(401) });
    await expect(renderLayout()).rejects.toThrow("NEXT_REDIRECT:/login");
  });
});

describe("requireProjectPageAccess", () => {
  it("returns auth, project and accessLevel", async () => {
    stub({ project: ok({ ...PROJECT, accessLevel: "viewer" }) });
    await expect(requireProjectPageAccess("project-1")).resolves.toEqual({
      auth: AUTH,
      project: PROJECT,
      accessLevel: "viewer",
    });
  });

  it.each([403, 404, 422])("calls notFound() on API status %s", async (status) => {
    stub({ project: fail(status) });
    await expect(requireProjectPageAccess("missing")).rejects.toThrow("NEXT_NOT_FOUND");
  });

  it("throws on unexpected API failures", async () => {
    stub({ project: fail(500) });
    await expect(requireProjectPageAccess("project-1")).rejects.toThrow("Failed to load project (500)");
  });
});

describe("canViewEntityInProject / requireEntityInProject", () => {
  it("allows an entity in the path project", async () => {
    stub({ entity: ok({ projectUuid: "project-1", accessLevel: "viewer" }) });
    await expect(canViewEntityInProject(AUTH as never, "task", "task-1", "project-1")).resolves.toBe(true);
    expect(mocks.apiCall).toHaveBeenCalledWith("/entity-access/task/task-1");
    await expect(requireEntityInProject(AUTH as never, "task", "task-1", "project-1")).resolves.toBeUndefined();
    expect(mocks.notFound).not.toHaveBeenCalled();
  });

  it("rejects an entity that belongs to a different project (e.g. private entity under a public URL)", async () => {
    stub({ entity: ok({ projectUuid: "private-project", accessLevel: "editor" }) });
    await expect(canViewEntityInProject(AUTH as never, "document", "doc-1", "public-project")).resolves.toBe(false);
    await expect(requireEntityInProject(AUTH as never, "document", "doc-1", "public-project")).rejects.toThrow(
      "NEXT_NOT_FOUND",
    );
  });

  it.each([403, 404, 422])("rejects missing / inaccessible entities (API %s)", async (status) => {
    stub({ entity: fail(status) });
    await expect(canViewEntityInProject(AUTH as never, "proposal", "p-1", "project-1")).resolves.toBe(false);
    await expect(requireEntityInProject(AUTH as never, "proposal", "p-1", "project-1")).rejects.toThrow(
      "NEXT_NOT_FOUND",
    );
  });

  it("throws on unexpected API failures", async () => {
    stub({ entity: fail(500) });
    await expect(canViewEntityInProject(AUTH as never, "idea", "i-1", "project-1")).rejects.toThrow(
      "Failed to check access (500)",
    );
  });
});

describe("dashboard/[ideaUuid] redirect page", () => {
  const call = () =>
    DashboardIdeaRedirect({
      params: Promise.resolve({ uuid: "project-1", ideaUuid: "idea-1" }),
      searchParams: Promise.resolve({ tab: "proposal" }),
    });

  it("redirects to the panel URL when the idea is in the project", async () => {
    stub({
      project: ok({ ...PROJECT, accessLevel: "viewer" }),
      entity: ok({ projectUuid: "project-1", accessLevel: "viewer" }),
    });
    await expect(call()).rejects.toThrow("NEXT_REDIRECT:/projects/project-1/dashboard?panel=idea-1&tab=proposal");
  });

  it("404s when the idea belongs to another project", async () => {
    stub({
      project: ok({ ...PROJECT, accessLevel: "editor" }),
      entity: ok({ projectUuid: "other", accessLevel: "editor" }),
    });
    await expect(call()).rejects.toThrow("NEXT_NOT_FOUND");
    expect(mocks.redirect).not.toHaveBeenCalled();
  });
});
