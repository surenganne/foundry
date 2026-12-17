"use client"

import * as React from "react"
import {
  Bot,
  CircuitBoard,
  Cpu,
  Sparkles,
  Terminal,
  Workflow,
  type LucideIcon,
} from "lucide-react"

import { cn } from "@/lib/utils"

type AvatarForm = "animated" | "static"

interface AgentIconPreset {
  id: string
  Icon: LucideIcon
  svgPaths: string
}

interface AgentTonePreset {
  id: string
  className: string
  svgBg: string
  svgStroke: string
  svgRing: string
}

const AGENT_ICONS: readonly AgentIconPreset[] = [
  {
    id: "bot",
    Icon: Bot,
    svgPaths:
      '<path d="M12 8V4H8"/><rect width="16" height="12" x="4" y="8" rx="2"/><path d="M2 14h2"/><path d="M20 14h2"/><path d="M15 13v2"/><path d="M9 13v2"/>',
  },
  {
    id: "cpu",
    Icon: Cpu,
    svgPaths:
      '<rect width="16" height="16" x="4" y="4" rx="2"/><rect width="6" height="6" x="9" y="9" rx="1"/><path d="M15 2v2"/><path d="M15 20v2"/><path d="M2 15h2"/><path d="M2 9h2"/><path d="M20 15h2"/><path d="M20 9h2"/><path d="M9 2v2"/><path d="M9 20v2"/>',
  },
  {
    id: "terminal",
    Icon: Terminal,
    svgPaths: '<polyline points="4 17 10 11 4 5"/><line x1="12" x2="20" y1="19" y2="19"/>',
  },
  {
    id: "circuit-board",
    Icon: CircuitBoard,
    svgPaths:
      '<rect width="18" height="18" x="3" y="3" rx="2"/><path d="M11 9h4a2 2 0 0 0 2-2V3"/><circle cx="9" cy="9" r="2"/><path d="M7 21v-4a2 2 0 0 1 2-2h4"/><circle cx="15" cy="15" r="2"/>',
  },
  {
    id: "workflow",
    Icon: Workflow,
    svgPaths:
      '<rect width="8" height="8" x="3" y="3" rx="2"/><path d="M7 11v4a2 2 0 0 0 2 2h4"/><rect width="8" height="8" x="13" y="13" rx="2"/>',
  },
  {
    id: "sparkles",
    Icon: Sparkles,
    svgPaths:
      '<path d="M9.937 15.5A2 2 0 0 0 8.5 14.063l-6.135-1.582a.5.5 0 0 1 0-.962L8.5 9.936A2 2 0 0 0 9.937 8.5l1.582-6.135a.5.5 0 0 1 .963 0L14.063 8.5A2 2 0 0 0 15.5 9.937l6.135 1.581a.5.5 0 0 1 0 .964L15.5 14.063a2 2 0 0 0-1.437 1.437l-1.582 6.135a.5.5 0 0 1-.963 0z"/><path d="M20 3v4"/><path d="M22 5h-4"/>',
  },
]

// Cohesive Emerald Anvil & Obsidian palette — crisp contrast in both light and dark themes.
const AGENT_TONES: readonly AgentTonePreset[] = [
  {
    id: "emerald",
    className:
      "bg-emerald-500/15 text-emerald-700 ring-1 ring-inset ring-emerald-600/25 dark:bg-emerald-500/20 dark:text-emerald-300 dark:ring-emerald-400/30",
    svgBg: "#ECFDF5",
    svgStroke: "#047857",
    svgRing: "#A7F3D0",
  },
  {
    id: "teal",
    className:
      "bg-teal-500/15 text-teal-700 ring-1 ring-inset ring-teal-600/25 dark:bg-teal-500/20 dark:text-teal-300 dark:ring-teal-400/30",
    svgBg: "#F0FDFA",
    svgStroke: "#0F766E",
    svgRing: "#99F6E4",
  },
  {
    id: "obsidian",
    className:
      "bg-slate-900/10 text-slate-800 ring-1 ring-inset ring-slate-900/20 dark:bg-slate-100/15 dark:text-slate-200 dark:ring-slate-300/25",
    svgBg: "#F1F5F9",
    svgStroke: "#1E293B",
    svgRing: "#CBD5E1",
  },
  {
    id: "cyan",
    className:
      "bg-cyan-500/15 text-cyan-700 ring-1 ring-inset ring-cyan-600/25 dark:bg-cyan-500/20 dark:text-cyan-300 dark:ring-cyan-400/30",
    svgBg: "#ECFEFF",
    svgStroke: "#0E7490",
    svgRing: "#A5F3FC",
  },
  {
    id: "amber",
    className:
      "bg-amber-500/15 text-amber-800 ring-1 ring-inset ring-amber-600/25 dark:bg-amber-500/20 dark:text-amber-300 dark:ring-amber-400/30",
    svgBg: "#FFFBEB",
    svgStroke: "#92400E",
    svgRing: "#FDE68A",
  },
  {
    id: "indigo",
    className:
      "bg-indigo-500/15 text-indigo-700 ring-1 ring-inset ring-indigo-600/25 dark:bg-indigo-500/20 dark:text-indigo-300 dark:ring-indigo-400/30",
    svgBg: "#EEF2FF",
    svgStroke: "#4338CA",
    svgRing: "#C7D2FE",
  },
]

function hashAgentName(name: string): number {
  const normalized = name.trim().toLowerCase()
  let hash = 2166136261
  for (let i = 0; i < normalized.length; i++) {
    hash ^= normalized.charCodeAt(i)
    hash = Math.imul(hash, 16777619)
  }
  return hash >>> 0
}

export function getAgentIconSpec(name: string): {
  iconId: string
  toneId: string
  Icon: LucideIcon
  toneClassName: string
} {
  const hash = hashAgentName(name)
  const iconPreset = AGENT_ICONS[hash % AGENT_ICONS.length]
  const tonePreset = AGENT_TONES[Math.floor(hash / AGENT_ICONS.length) % AGENT_TONES.length]
  return {
    iconId: iconPreset.id,
    toneId: tonePreset.id,
    Icon: iconPreset.Icon,
    toneClassName: tonePreset.className,
  }
}

/**
 * Generate a self-contained SVG data URI for non-React DOM callers (e.g.
 * mention-editor popups), matching the exact icon and tone of `<AgentAvatar>`.
 */
export function getAgentAvatarDataUri(name: string, _form?: AvatarForm): string {
  const hash = hashAgentName(name)
  const iconPreset = AGENT_ICONS[hash % AGENT_ICONS.length]
  const tonePreset = AGENT_TONES[Math.floor(hash / AGENT_ICONS.length) % AGENT_TONES.length]
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 36 36"><rect x="0.5" y="0.5" width="35" height="35" rx="8" fill="${tonePreset.svgBg}" stroke="${tonePreset.svgRing}"/><g transform="translate(8 8) scale(0.833)" fill="none" stroke="${tonePreset.svgStroke}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${iconPreset.svgPaths}</g></svg>`
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`
}

const SIZE_PX = { xs: 20, sm: 24, md: 32, lg: 40 } as const

export type AgentAvatarSize = keyof typeof SIZE_PX | number

export interface AgentAvatarProps {
  /** Agent display name — deterministically selects icon + badge tone. */
  name: string
  /** Preset (xs/sm/md/lg) or an explicit pixel size. Defaults to "md" (32px). */
  size?: AgentAvatarSize
  /** Subtle hover/ambient transition. Defaults to true; forced off under
   *  `prefers-reduced-motion: reduce`. */
  animate?: boolean
  className?: string
}

/**
 * The single shared source of agent-avatar rendering: a deterministic Foundry
 * tech icon (Lucide) on an Emerald Anvil & Obsidian tinted badge, seeded by the
 * agent's name.
 */
export function AgentAvatar({
  name,
  size = "md",
  animate = true,
  className,
}: AgentAvatarProps) {
  // Start assuming motion is allowed so SSR and first client render match.
  const [prefersReducedMotion, setPrefersReducedMotion] = React.useState(false)

  React.useEffect(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
      return
    }
    const mql = window.matchMedia("(prefers-reduced-motion: reduce)")
    setPrefersReducedMotion(mql.matches)
    const onChange = (event: MediaQueryListEvent) =>
      setPrefersReducedMotion(event.matches)
    mql.addEventListener?.("change", onChange)
    return () => mql.removeEventListener?.("change", onChange)
  }, [])

  const wantAnimated = animate && !prefersReducedMotion
  const form: AvatarForm = wantAnimated ? "animated" : "static"

  const { iconId, toneId, Icon, toneClassName } = React.useMemo(
    () => getAgentIconSpec(name),
    [name]
  )

  const px = typeof size === "number" ? size : SIZE_PX[size]
  const iconPx = Math.max(10, Math.round(px * 0.56))

  return (
    <span
      data-slot="agent-avatar"
      data-motion={form}
      data-icon={iconId}
      data-tone={toneId}
      role="img"
      aria-label={name}
      className={cn(
        "relative inline-flex shrink-0 select-none items-center justify-center overflow-hidden rounded-md",
        toneClassName,
        wantAnimated && "transition-colors duration-200",
        className
      )}
      style={{ width: px, height: px }}
    >
      <Icon
        size={iconPx}
        strokeWidth={px <= 18 ? 2.2 : 1.9}
        aria-hidden
      />
    </span>
  )
}

export default AgentAvatar
