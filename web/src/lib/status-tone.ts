// Single source of truth for status color. Components pick a *tone*; the tone
// resolves to the semantic tokens in globals.css (--success/--warning/--info/
// --review + --primary/--destructive/--muted), so light/dark stay AA by
// construction and nothing hardcodes hex. Class strings are literals so
// Tailwind's scanner sees them.

export type StatusTone =
  | "neutral"
  | "accent"
  | "info"
  | "success"
  | "warning"
  | "danger"
  | "review";

/** Tinted chip: tone color on its own 12% tint. */
export const TONE_BADGE: Record<StatusTone, string> = {
  neutral: "bg-secondary text-muted-foreground",
  accent: "bg-primary/12 text-primary",
  info: "bg-info/12 text-info",
  success: "bg-success/12 text-success",
  warning: "bg-warning/12 text-warning",
  danger: "bg-destructive/12 text-destructive",
  review: "bg-review/12 text-review",
};

/** Solid fill for dots, progress bars and rails. */
export const TONE_SOLID: Record<StatusTone, string> = {
  neutral: "bg-muted-foreground",
  accent: "bg-primary",
  info: "bg-info",
  success: "bg-success",
  warning: "bg-warning",
  danger: "bg-destructive",
  review: "bg-review",
};

/** Text-only emphasis. */
export const TONE_TEXT: Record<StatusTone, string> = {
  neutral: "text-muted-foreground",
  accent: "text-primary",
  info: "text-info",
  success: "text-success",
  warning: "text-warning",
  danger: "text-destructive",
  review: "text-review",
};

/** Hairline border in the tone. */
export const TONE_BORDER: Record<StatusTone, string> = {
  neutral: "border-border",
  accent: "border-primary/40",
  info: "border-info/40",
  success: "border-success/40",
  warning: "border-warning/40",
  danger: "border-destructive/40",
  review: "border-review/40",
};

const TONE_VAR: Record<StatusTone, string> = {
  neutral: "--muted-foreground",
  accent: "--primary",
  info: "--info",
  success: "--success",
  warning: "--warning",
  danger: "--destructive",
  review: "--review",
};

/** CSS/SVG color (inline `style`, `fill`, `stroke`). Theme-aware, no JS needed. */
export function toneColor(tone: StatusTone, alpha?: number): string {
  const v = `var(${TONE_VAR[tone]})`;
  return alpha === undefined ? `hsl(${v})` : `hsl(${v} / ${alpha})`;
}

/**
 * Concrete color string for Canvas 2D, which can't resolve `var()`. Reads the
 * live token, so call it per paint (theme can change). SSR-safe fallback is a
 * mid grey.
 */
export function resolveToneColor(tone: StatusTone, alpha?: number): string {
  return resolveTokenColor(TONE_VAR[tone], alpha);
}

/** Same as resolveToneColor for any HSL-triplet token (e.g. `--card`, `--border`). */
export function resolveTokenColor(cssVar: string, alpha?: number): string {
  if (typeof document === "undefined") return "hsl(215 16% 42%)";
  const raw = getComputedStyle(document.documentElement).getPropertyValue(cssVar).trim();
  if (!raw) return "hsl(215 16% 42%)";
  return alpha === undefined ? `hsl(${raw})` : `hsl(${raw} / ${alpha})`;
}

// Lifecycle vocabularies. Emerald (accent) is reserved for "done" — the pipeline's goal state.
export const TASK_STATUS_TONE: Record<string, StatusTone> = {
  open: "warning",
  assigned: "info",
  in_progress: "success",
  to_verify: "review",
  done: "accent",
  closed: "neutral",
};

export const PROPOSAL_STATUS_TONE: Record<string, StatusTone> = {
  draft: "neutral",
  pending: "warning",
  approved: "success",
  rejected: "danger",
  revised: "info",
  closed: "neutral",
};

export const toneForTask = (status: string): StatusTone => TASK_STATUS_TONE[status] ?? "neutral";
export const toneForProposal = (status: string): StatusTone => PROPOSAL_STATUS_TONE[status] ?? "neutral";
