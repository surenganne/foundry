// @vitest-environment jsdom
//
// AgentAvatar — the single shared source of agent-avatar rendering.
// Verifies deterministic icon + tone selection, reduced-motion handling, and sizing.

import { describe, it, expect, vi, afterEach } from "vitest"
import { render, cleanup } from "@testing-library/react"

import { AgentAvatar, getAgentIconSpec } from "@/components/ui/agent-avatar"

function mockMatchMedia(reduce: boolean) {
  const mql = {
    matches: reduce,
    media: "(prefers-reduced-motion: reduce)",
    onchange: null,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    addListener: vi.fn(),
    removeListener: vi.fn(),
    dispatchEvent: vi.fn(),
  }
  window.matchMedia = vi.fn().mockReturnValue(mql) as unknown as typeof window.matchMedia
  return mql
}

function agentAvatarRoot(): HTMLElement {
  const el = document.querySelector('[data-slot="agent-avatar"]')
  if (!el) throw new Error("agent-avatar root not rendered")
  return el as HTMLElement
}

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

describe("getAgentIconSpec", () => {
  it("is deterministic: same name → identical icon and tone", () => {
    const a = getAgentIconSpec("Admin Claude")
    const b = getAgentIconSpec("  admin claude  ")
    expect(a.iconId).toBe(b.iconId)
    expect(a.toneId).toBe(b.toneId)
  })

  it("distributes across distinct agent names", () => {
    const specs = ["Admin Claude", "Codex", "Foundry Test Agent", "Reviewer", "Planner", "Builder"].map(
      (n) => `${getAgentIconSpec(n).iconId}:${getAgentIconSpec(n).toneId}`
    )
    expect(new Set(specs).size).toBeGreaterThan(1)
  })
})

describe("AgentAvatar (component)", () => {
  it("renders an accessible icon badge", () => {
    mockMatchMedia(false)
    render(<AgentAvatar name="Admin Claude" />)
    const root = agentAvatarRoot()
    expect(root.getAttribute("role")).toBe("img")
    expect(root.getAttribute("aria-label")).toBe("Admin Claude")
    expect(root.querySelector("svg")).toBeTruthy()
  })

  it("marks animated by default when reduced motion is not requested", () => {
    mockMatchMedia(false)
    render(<AgentAvatar name="Admin Claude" />)
    expect(agentAvatarRoot().getAttribute("data-motion")).toBe("animated")
  })

  it("marks static when prefers-reduced-motion is set", () => {
    mockMatchMedia(true)
    render(<AgentAvatar name="Admin Claude" />)
    expect(agentAvatarRoot().getAttribute("data-motion")).toBe("static")
  })

  it("marks static when animate={false} regardless of motion pref", () => {
    mockMatchMedia(false)
    render(<AgentAvatar name="Admin Claude" animate={false} />)
    expect(agentAvatarRoot().getAttribute("data-motion")).toBe("static")
  })

  it("maps preset and numeric sizes to fixed pixel dimensions", () => {
    mockMatchMedia(false)
    const { rerender } = render(<AgentAvatar name="Codex" size="sm" />)
    expect(agentAvatarRoot().style.width).toBe("24px")
    expect(agentAvatarRoot().style.height).toBe("24px")

    rerender(<AgentAvatar name="Codex" size={48} />)
    expect(agentAvatarRoot().style.width).toBe("48px")
    expect(agentAvatarRoot().style.height).toBe("48px")
  })
})
