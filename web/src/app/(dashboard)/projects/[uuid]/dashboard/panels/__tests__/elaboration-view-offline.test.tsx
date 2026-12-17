// @vitest-environment jsdom
// The "Waiting for agent" state must tell the user when no daemon is connected for the assigned agent.

import React from "react";
import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import { ElaborationView } from "../elaboration-view";

let presence: { connections: { agentUuid: string; effectiveStatus: string }[] } | null = null;
vi.mock("@/contexts/agent-presence-context", () => ({ useAgentPresenceOptional: () => presence }));
vi.mock("next-intl", () => ({ useTranslations: () => (key: string) => key }));
vi.mock("framer-motion", () => ({ motion: { div: (p: React.ComponentProps<"div">) => <div {...p} /> } }));
vi.mock("@/components/elaboration-panel", () => ({ ElaborationPanel: () => null }));
vi.mock("@/components/markdown-content", () => ({ MarkdownContent: () => null }));
vi.mock("../assignee-section", () => ({ AssigneeSection: () => null }));

const idea = {
  uuid: "i-1", status: "elaborating", content: "", assignee: { type: "agent", uuid: "agent-1", name: "A" },
} as never;

const view = () =>
  render(<ElaborationView idea={idea} elaboration={null} isLoading={false} onRefresh={() => {}} />);

describe("ElaborationView waiting state", () => {
  it("warns when the assigned agent has no online connection", () => {
    presence = { connections: [{ agentUuid: "agent-1", effectiveStatus: "offline" }] };
    view();
    expect(screen.getByTestId("agent-offline-warning")).toBeTruthy();
  });

  it("stays quiet when the agent is online", () => {
    presence = { connections: [{ agentUuid: "agent-1", effectiveStatus: "online" }] };
    view();
    expect(screen.queryByTestId("agent-offline-warning")).toBeNull();
  });

  it("stays quiet when presence is unknown", () => {
    presence = null;
    view();
    expect(screen.queryByTestId("agent-offline-warning")).toBeNull();
  });
});
