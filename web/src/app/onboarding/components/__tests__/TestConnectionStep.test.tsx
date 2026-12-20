// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { act, cleanup, render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import en from "../../../../../messages/en.json";

vi.mock("@/components/ui/agent-avatar", () => ({ AgentAvatar: () => <span /> }));
vi.mock("@/components/install-guide/CodeBlock", () => ({ CodeBlock: () => <pre /> }));

import { TestConnectionStep } from "../TestConnectionStep";

class FakeEventSource {
  static instances: FakeEventSource[] = [];
  onmessage: ((e: { data: string }) => void) | null = null;
  onerror: (() => void) | null = null;
  onopen: (() => void) | null = null;
  close = vi.fn();
  constructor(public url: string) { FakeEventSource.instances.push(this); }
}

const onNext = vi.fn();
const onConnectionVerified = vi.fn();

function mount() {
  return render(
    <NextIntlClientProvider locale="en" messages={en}>
      <TestConnectionStep onNext={onNext} agentUuid="agent-1" agentName="Alice" onConnectionVerified={onConnectionVerified} />
    </NextIntlClientProvider>,
  );
}
const live = () => FakeEventSource.instances[FakeEventSource.instances.length - 1];

beforeEach(() => {
  vi.useFakeTimers();
  FakeEventSource.instances = [];
  onNext.mockReset();
  onConnectionVerified.mockReset();
  vi.stubGlobal("EventSource", FakeEventSource);
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("TestConnectionStep failure states", () => {
  it("shows a timeout notice with retry and skip after 45s, and still connects on a late check-in", () => {
    mount();
    expect(screen.queryByRole("alert")).toBeNull();
    act(() => { vi.advanceTimersByTime(45_000); });
    expect(screen.getByRole("alert")).toHaveTextContent(en.onboarding.testConnection.timedOut);
    expect(screen.getByRole("button", { name: en.onboarding.testConnection.checkAgain })).toBeInTheDocument();

    act(() => { live().onmessage?.({ data: JSON.stringify({ type: "new_notification", action: "agent_checkin", entityUuid: "agent-1" }) }); });
    expect(onConnectionVerified).toHaveBeenCalledTimes(1);
    expect(screen.getByText(en.onboarding.testConnection.connected)).toBeInTheDocument();
  });

  it("skip leaves the step and check again opens a fresh stream", () => {
    mount();
    act(() => { vi.advanceTimersByTime(45_000); });
    act(() => { screen.getByRole("button", { name: en.onboarding.testConnection.checkAgain }).click(); });
    expect(FakeEventSource.instances).toHaveLength(2);
    expect(FakeEventSource.instances[0].close).toHaveBeenCalled();
    expect(screen.queryByRole("alert")).toBeNull();
    act(() => { vi.advanceTimersByTime(45_000); });
    act(() => { screen.getByRole("button", { name: en.onboarding.skip }).click(); });
    expect(onNext).toHaveBeenCalledTimes(1);
  });

  it("reports a dropped live connection and clears it once the stream reopens", () => {
    mount();
    act(() => { live().onerror?.(); });
    expect(screen.getByRole("alert")).toHaveTextContent(en.onboarding.testConnection.streamError);
    act(() => { live().onopen?.(); });
    expect(screen.queryByRole("alert")).toBeNull();
  });
});
