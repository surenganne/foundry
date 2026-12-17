// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import en from "../../../../../messages/en.json";

const { authFetch, push } = vi.hoisted(() => ({ authFetch: vi.fn(), push: vi.fn() }));
vi.mock("@/lib/auth-client", () => ({ authFetch }));
vi.mock("@/hooks/use-progress-router", () => ({ useRouter: () => ({ push }) }));
vi.mock("@/components/agent-presence", () => ({ DaemonConnectCta: () => null }));

import { CompletionStep } from "../CompletionStep";

function ok(data: unknown) { return new Response(JSON.stringify({ success: true, data })); }
function fail() { return new Response(JSON.stringify({ success: false, error: { code: "INTERNAL_ERROR" } }), { status: 500 }); }
function mount() {
  return render(<NextIntlClientProvider locale="en" messages={en}><CompletionStep createdAgent={null} /></NextIntlClientProvider>);
}

beforeEach(() => {
  vi.stubGlobal("localStorage", { getItem: vi.fn(), setItem: vi.fn(), removeItem: vi.fn() });
  authFetch.mockReset();
  push.mockReset();
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("CompletionStep starter team card", () => {
  it("offers the recommended starter team with a plain-language summary and a skip option", () => {
    mount();
    expect(screen.getByText("Optional: start with a starter team")).toBeInTheDocument();
    expect(screen.getByText("Foundry Hybrid Squad")).toBeInTheDocument();
    expect(screen.getByText(en.settings.teams.starter.presets["foundry-hybrid"].summary)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Deploy Foundry Hybrid Squad" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Skip for now" })).toBeInTheDocument();
  });

  it("deploys the recommended preset and then links to the teams page", async () => {
    authFetch.mockResolvedValue(ok({ team: {}, createdAgents: [] }));
    const user = userEvent.setup();
    mount();

    await user.click(screen.getByRole("button", { name: "Deploy Foundry Hybrid Squad" }));

    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("“Foundry Hybrid Squad” is ready."));
    expect(authFetch).toHaveBeenCalledWith("/api/agent-teams/presets", expect.objectContaining({ method: "POST", body: JSON.stringify({ presetId: "foundry-hybrid" }) }));

    await user.click(screen.getByRole("button", { name: "View teams" }));
    expect(push).toHaveBeenCalledWith("/settings/teams");
  });

  it("shows an error and keeps the card when deployment fails", async () => {
    authFetch.mockResolvedValue(fail());
    const user = userEvent.setup();
    mount();

    await user.click(screen.getByRole("button", { name: "Deploy Foundry Hybrid Squad" }));

    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("We couldn’t deploy the team."));
    expect(screen.getByRole("button", { name: "Deploy Foundry Hybrid Squad" })).toBeEnabled();
  });

  it("hides the card when skipped without calling the API", async () => {
    const user = userEvent.setup();
    mount();

    await user.click(screen.getByRole("button", { name: "Skip for now" }));

    expect(screen.queryByText("Optional: start with a starter team")).not.toBeInTheDocument();
    expect(authFetch).not.toHaveBeenCalled();
  });
});
