// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import en from "../../../../../../../messages/en.json";
import { ProjectAccessProvider, type ProjectAccessLevel } from "@/contexts/project-access-context";
import { ProjectSettingsNav } from "../project-settings-nav";
import { ProjectSettingsProvider } from "../project-settings-context";
import { TeamPane } from "../team-pane";

const { authFetch, toastSuccess, push } = vi.hoisted(() => ({
  authFetch: vi.fn(),
  toastSuccess: vi.fn(),
  push: vi.fn(),
}));
vi.mock("@/lib/auth-client", () => ({ authFetch }));
vi.mock("next/navigation", () => ({
  usePathname: () => "/projects/project-one/settings/team",
}));
vi.mock("@/hooks/use-progress-router", () => ({ useRouter: () => ({ refresh: vi.fn(), replace: vi.fn(), push }) }));
vi.mock("@/components/ui/agent-avatar", () => ({ AgentAvatar: () => <span /> }));
vi.mock("sonner", () => ({ toast: { success: toastSuccess } }));

const team = {
  projectUuid: "project-one", templateUuid: "template-one", templateName: "Personal team", frozen: false, overrides: {},
  roles: { product: [], development: [], review: [], lead: [{ agentUuid: "agent-one", agentName: "Alice", eligible: true, hasProjectAccess: true, missingPermissions: [], online: true, activeCount: 0 }] },
};

function mount(accessLevel: ProjectAccessLevel = "editor") {
  return render(<NextIntlClientProvider locale="en" messages={en}><ProjectAccessProvider accessLevel={accessLevel}>
    <ProjectSettingsProvider projectUuid="project-one">
      <ProjectSettingsNav projectUuid="project-one" />
      <TeamPane projectUuid="project-one" />
    </ProjectSettingsProvider>
  </ProjectAccessProvider></NextIntlClientProvider>);
}

beforeEach(() => {
  toastSuccess.mockReset();
  push.mockReset();
  authFetch.mockReset();
  authFetch.mockImplementation(async (url: string, init?: RequestInit) => {
    const data = url.endsWith("/candidates") ? [] : url === "/api/agent-teams" ? [{ uuid: "template-one", name: "Personal team", members: [{ role: "lead", agentUuid: "agent-one" }] }] : { team: init?.method === "PUT" ? { ...team, ...JSON.parse(init.body as string) } : team };
    return new Response(JSON.stringify({ success: true, data }));
  });
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(JSON.stringify({ success: true, data: { visibility: "private", accessLevel: "viewer" } }))));
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  Element.prototype.scrollIntoView = vi.fn();
  Element.prototype.hasPointerCapture = vi.fn().mockReturnValue(false);
  Element.prototype.setPointerCapture = vi.fn();
  Element.prototype.releasePointerCapture = vi.fn();
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

async function dirtyTeam(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByRole("button", { name: "Remove Alice" }));
  await waitFor(() => expect(screen.getByRole("button", { name: "Save team" })).toBeEnabled());
}

describe("Project settings Team pane", () => {
  it("renders the section rail with the active pane marked and loads team data", async () => {
    mount();
    expect(screen.getByRole("navigation", { name: en.projectSettings.nav.ariaLabel })).toBeInTheDocument();
    expect(screen.getAllByRole("link")).toHaveLength(4);
    expect(screen.getByRole("link", { name: "Team" })).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("link", { name: "Access" })).toHaveAttribute("href", "/projects/project-one/settings/access");
    expect(await screen.findByRole("group", { name: "Lead" })).toBeInTheDocument();
    expect(authFetch).toHaveBeenCalledWith("/api/projects/project-one/team", expect.anything());
  });

  it.each(["viewer", "editor"] as const)("lets a private project's non-admin %s save personal overrides independently of the access lock", async (accessLevel) => {
    const user = userEvent.setup();
    mount(accessLevel);
    await dirtyTeam(user);
    if (accessLevel === "viewer") expect(screen.getByText(en.projectTeam.viewer)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Hand off…" })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Save team" }));
    await waitFor(() => expect(toastSuccess).toHaveBeenCalledWith(en.projectTeam.saved));
    expect(authFetch).toHaveBeenCalledWith("/api/projects/project-one/team", expect.objectContaining({ method: "PUT", body: JSON.stringify({ templateUuid: "template-one", overrides: { lead: [] } }) }));
  });

  it("guards links outside the settings rail (sidebar, project bar) while dirty", async () => {
    const user = userEvent.setup();
    render(<NextIntlClientProvider locale="en" messages={en}><ProjectAccessProvider accessLevel="editor">
      <ProjectSettingsProvider projectUuid="project-one">
        <a href="/projects">Workspace projects</a>
        <a href="https://example.invalid/docs">External docs</a>
        <TeamPane projectUuid="project-one" />
      </ProjectSettingsProvider>
    </ProjectAccessProvider></NextIntlClientProvider>);
    // Clean draft: the link is left alone.
    await screen.findByRole("group", { name: "Lead" });
    const link = screen.getByRole("link", { name: "Workspace projects" });
    expect(link.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, button: 0 }))).toBe(true);
    await dirtyTeam(user);
    // Dirty draft: an internal link opens the discard dialog; an external one is untouched.
    const external = screen.getByRole("link", { name: "External docs" });
    expect(external.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, button: 0 }))).toBe(true);
    await user.click(link);
    expect(screen.getByRole("alertdialog", { name: en.projectTeam.discardTitle })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: en.projectTeam.discard }));
    expect(push).toHaveBeenCalledWith("/projects");
  });

  it("guards section links when dirty: keep editing cancels, discard navigates", async () => {
    const user = userEvent.setup();
    mount();
    await dirtyTeam(user);
    await user.click(screen.getByRole("link", { name: "General" }));
    expect(screen.getByRole("alertdialog", { name: en.projectTeam.discardTitle })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: en.projectTeam.keepEditing }));
    expect(push).not.toHaveBeenCalled();
    await user.click(screen.getByRole("link", { name: "Access" }));
    await user.click(screen.getByRole("button", { name: en.projectTeam.discard }));
    expect(push).toHaveBeenCalledWith("/projects/project-one/settings/access");
  });

  it("does not navigate away while a save is pending", async () => {
    const user = userEvent.setup();
    mount();
    await dirtyTeam(user);
    let finishSave!: (response: Response) => void;
    authFetch.mockImplementationOnce(() => new Promise<Response>((resolve) => { finishSave = resolve; }));
    await user.click(screen.getByRole("button", { name: "Save team" }));
    await user.click(screen.getByRole("link", { name: "Access" }));
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(push).not.toHaveBeenCalled();
    finishSave(new Response(JSON.stringify({ success: true, data: { team: { ...team, overrides: { lead: [] } } } })));
    await waitFor(() => expect(toastSuccess).toHaveBeenCalledWith(en.projectTeam.saved));
  });
});
