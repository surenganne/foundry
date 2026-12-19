// src/app/(dashboard)/projects/[uuid]/graph/node-status.ts
//
// Shared status presentation for resource-graph nodes. The canvas painter
// (mindmap-canvas.tsx) consumes `(type, statusValue)` and needs ONE source of
// truth for the label key and tone. Colors come from the semantic tokens via
// `@/lib/status-tone`: the DOM badge uses `colorClass` (TONE_BADGE), the canvas
// resolves `tone` with `resolveToneColor` at paint time (theme-aware).
//
// Vocabularies:
//   - idea     -> derived `badgeHint` (ideaTracker.badge.* labels)
//   - proposal/task -> raw lifecycle status (PROPOSAL/TASK_STATUS_TONE)
//   - document -> Document.type (PRD / Tech Design / ...)
//
// An unmapped or sentinel status resolves to `UNKNOWN_FALLBACK` so the renderer
// never crashes on a missing key.

import type { ResourceGraphNodeType } from "@/types/api";
import {
  PROPOSAL_STATUS_TONE,
  TASK_STATUS_TONE,
  TONE_BADGE,
  type StatusTone,
} from "@/lib/status-tone";

export interface NodeStatusVisual {
  /** Full i18n key — pass directly to t() (e.g. `useTranslations()` root). */
  labelKey: string;
  /** Tailwind classes for the DOM badge (TONE_BADGE[tone]). */
  colorClass: string;
  /** Semantic tone; the canvas resolves it to a concrete color at paint time. */
  tone: StatusTone;
}

// Idea badgeHint vocabulary (mirrors idea-card.tsx's badgeHintColor):
// grey = not started/closed, review = AI working, warning = human action,
// success = complete.
const IDEA_BADGE_HINT: Record<string, { labelKeySuffix: string; tone: StatusTone }> = {
  open: { labelKeySuffix: "open", tone: "neutral" },
  researching: { labelKeySuffix: "researching", tone: "review" },
  answer_questions: { labelKeySuffix: "answerQuestions", tone: "warning" },
  planning: { labelKeySuffix: "planning", tone: "review" },
  review_proposal: { labelKeySuffix: "reviewProposal", tone: "warning" },
  building: { labelKeySuffix: "building", tone: "review" },
  verify_work: { labelKeySuffix: "verifyWork", tone: "warning" },
  done: { labelKeySuffix: "done", tone: "success" },
  closed: { labelKeySuffix: "closed", tone: "neutral" },
};

const badgeMap = (m: Record<string, StatusTone>): Record<string, string> =>
  Object.fromEntries(Object.entries(m).map(([k, t]) => [k, TONE_BADGE[t]]));

// Proposal / Task lifecycle vocabulary (node-tooltip.tsx re-imports these).
export const PROPOSAL_STATUS_COLOR: Record<string, string> = badgeMap(PROPOSAL_STATUS_TONE);
export const TASK_STATUS_COLOR: Record<string, string> = badgeMap(TASK_STATUS_TONE);

// Status raw enum value → `status.*` key suffix (same as node-tooltip's
// STATUS_I18N). idea badgeHint values are NOT in here — they route through
// `ideaTracker.badge.*` (IDEA_BADGE_HINT above).
export const STATUS_I18N: Record<string, string> = {
  open: "open",
  // proposal
  draft: "draft",
  pending: "pendingReview",
  approved: "approved",
  rejected: "rejected",
  revised: "draft", // no dedicated key; matches surface palette
  // task
  assigned: "assigned",
  in_progress: "inProgress",
  to_verify: "toVerify",
  done: "done",
  closed: "closed",
};

// ---------------------------------------------------------------------------
// Document type vocabulary — LIFTED verbatim from node-tooltip.tsx.
// ---------------------------------------------------------------------------
export const DOC_TYPE_TONE: Record<string, StatusTone> = {
  prd: "info",
  tech_design: "review",
  adr: "warning",
  spec: "success",
  guide: "accent",
  report: "warning",
  design: "review",
  note: "warning",
  other: "neutral",
};
export const DOC_TYPE_COLOR: Record<string, string> = badgeMap(DOC_TYPE_TONE);

export const DOC_TYPE_I18N: Record<string, string> = {
  prd: "documents.typePrd",
  tech_design: "documents.typeTechDesign",
  adr: "documents.typeAdr",
  spec: "documents.typeSpec",
  guide: "documents.typeGuide",
  report: "documents.typeReport",
  design: "documents.typeDesign",
  note: "documents.typeNote",
  other: "documents.typeOther",
};

// ---------------------------------------------------------------------------
// Sentinel + fallback
// ---------------------------------------------------------------------------

/**
 * Sentinel value the resource-graph service writes for a node whose status
 * could not be derived to a concrete state (e.g. an idea whose
 * `computeDerivedStatus` returned `badgeHint: null`). Keeping the field a
 * `string` keeps the payload self-describing; renderers map this to the
 * neutral fallback below.
 */
export const STATUS_UNKNOWN_SENTINEL = "unknown";

/**
 * Neutral fallback returned by `resolveNodeStatusVisual` for an unmapped or
 * sentinel status — guarantees the canvas/DOM renderers always receive a
 * concrete `{ labelKey, colorClass, bg, fg }` and never crash on a missing key.
 * `graph.status.unknown` is a NEW key, added to en.json.
 */
export const UNKNOWN_FALLBACK: NodeStatusVisual = {
  labelKey: "graph.status.unknown",
  colorClass: TONE_BADGE.neutral,
  tone: "neutral",
};

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

/**
 * Resolve a `(type, statusValue)` pair to a complete visual record.
 * Unknown / sentinel values resolve to `UNKNOWN_FALLBACK` (no crash).
 */
export function resolveNodeStatusVisual(
  type: ResourceGraphNodeType,
  statusValue: string,
): NodeStatusVisual {
  if (!statusValue || statusValue === STATUS_UNKNOWN_SENTINEL) {
    return UNKNOWN_FALLBACK;
  }

  if (type === "idea") {
    const entry = IDEA_BADGE_HINT[statusValue];
    if (!entry) return UNKNOWN_FALLBACK;
    return {
      labelKey: `ideaTracker.badge.${entry.labelKeySuffix}`,
      colorClass: TONE_BADGE[entry.tone],
      tone: entry.tone,
    };
  }

  if (type === "document") {
    const tone = DOC_TYPE_TONE[statusValue];
    const labelKey = DOC_TYPE_I18N[statusValue];
    if (!tone || !labelKey) return UNKNOWN_FALLBACK;
    return { labelKey, colorClass: TONE_BADGE[tone], tone };
  }

  // proposal | task — raw lifecycle status
  const tone = (type === "proposal" ? PROPOSAL_STATUS_TONE : TASK_STATUS_TONE)[statusValue];
  const suffix = STATUS_I18N[statusValue];
  if (!tone || !suffix) return UNKNOWN_FALLBACK;
  return { labelKey: `status.${suffix}`, colorClass: TONE_BADGE[tone], tone };
}

/**
 * Every concrete (i.e. non-fallback) status value the resolver knows, grouped
 * by node type. Exposed for unit testing (canvas↔DOM hex parity assertion).
 * Document type strings are listed under `document`.
 */
export const KNOWN_STATUS_VALUES: Record<ResourceGraphNodeType, string[]> = {
  idea: Object.keys(IDEA_BADGE_HINT),
  proposal: Object.keys(PROPOSAL_STATUS_COLOR),
  task: Object.keys(TASK_STATUS_COLOR),
  document: Object.keys(DOC_TYPE_COLOR),
};
