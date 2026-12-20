// @vitest-environment jsdom

import { renderHook } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import en from "../../../../messages/en.json";
import { useClientTypeLabel } from "@/components/agent-presence/hooks";

vi.mock("next-intl", async () => {
  const messages = (await import("../../../../messages/en.json")).default as unknown as Record<
    string,
    Record<string, string>
  >;
  return {
    useTranslations: (namespace: string) => (key: string) =>
      messages[namespace]?.[key] ?? `${namespace}.${key}`,
  };
});

describe("useClientTypeLabel", () => {
  it("renders the dsh product label through the shared presence resolver", () => {
    const { result } = renderHook(() => useClientTypeLabel());

    expect(result.current("dsh")).toBe("DeepSeek Harness");
  });

  it("renders the generic Unknown label for retired client types", () => {
    const { result } = renderHook(() => useClientTypeLabel());

    for (const retired of ["hermes", "pi", "openclaw"]) {
      expect(result.current(retired)).toBe("Unknown client");
    }
  });

  it("renders the TRAE CLI label for the trae client type", () => {
    const { result } = renderHook(() => useClientTypeLabel());

    expect(result.current("trae")).toBe("TRAE CLI");
  });

  it("renders the Cursor label for the cursor client type", () => {
    const { result } = renderHook(() => useClientTypeLabel());

    expect(result.current("cursor")).toBe("Cursor");
  });

  it("defines clientTrae in every supported locale", () => {
    for (const messages of [en]) {
      expect(messages.agentConnections.clientTrae).toBe("TRAE CLI");
    }
  });

  it("defines clientDsh in every supported locale", () => {
    for (const messages of [en]) {
      expect(messages.agentConnections.clientDsh).toBe("DeepSeek Harness");
    }
  });
});
