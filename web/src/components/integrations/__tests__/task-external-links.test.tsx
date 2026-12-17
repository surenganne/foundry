// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { authFetch, translate } = vi.hoisted(() => ({
  authFetch: vi.fn(),
  translate: (key: string, values?: Record<string, unknown>) => key + (values ? ` ${Object.values(values).join(" ")}` : ""),
}));
vi.mock("@/lib/auth-client", () => ({ authFetch }));
vi.mock("next-intl", () => ({ useTranslations: () => translate }));
import { TaskExternalLinks } from "../task-external-links";

const link = { connectionUuid: "c1", provider: "linear", connectionName: "L", externalId: "x1", externalKey: "ENG-12", externalUrl: "https://linear.app/t/ENG-12" };
const reply = (data: unknown, status = 200) => new Response(JSON.stringify({ success: status < 400, data }), { status });

beforeEach(() => authFetch.mockReset());
afterEach(cleanup);

describe("TaskExternalLinks", () => {
  it("renders an external-link badge with provider and key", async () => {
    authFetch.mockResolvedValue(reply([link, { ...link, externalId: "x2", externalKey: "BAD-1", externalUrl: "javascript:alert(1)" }]));
    render(<TaskExternalLinks taskUuid="t1" />);
    const anchor = await screen.findByRole("link", { name: /ENG-12/ });
    expect(anchor).toHaveAttribute("href", "https://linear.app/t/ENG-12");
    expect(anchor).toHaveAttribute("rel", "noopener noreferrer");
    expect(screen.getByText(/BAD-1/)).toBeInTheDocument();
    expect(screen.getAllByRole("link")).toHaveLength(1);
    expect(authFetch).toHaveBeenCalledWith("/api/tasks/t1/external-links", expect.anything());
  });
  it("renders nothing when there are no links or the request fails", async () => {
    authFetch.mockResolvedValue(reply([]));
    const { container, rerender } = render(<TaskExternalLinks taskUuid="t1" />);
    await waitFor(() => expect(authFetch).toHaveBeenCalled());
    expect(container).toBeEmptyDOMElement();
    authFetch.mockResolvedValue(reply(null, 403));
    rerender(<TaskExternalLinks taskUuid="t2" />);
    await waitFor(() => expect(authFetch).toHaveBeenCalledTimes(2));
    expect(container).toBeEmptyDOMElement();
  });
});
