import type { useTranslations } from "next-intl";
import type { BadgeHint } from "@/types/api";
import { formatDateTime } from "@/lib/format-date";
import { TONE_SOLID, toneForTask } from "@/lib/status-tone";

export type TranslateFn = ReturnType<typeof useTranslations>;

// ===== Panel Layout Constants =====

/** Width of side panels (idea detail, document, task detail) — used for side-by-side positioning */
export const PANEL_WIDTH_PX = 480;

// ===== Shared Task Types =====

/** Flattened task shape used across panel components */
export interface FlatTask {
  uuid: string;
  title: string;
  status: string;
  commentCount: number;
  assignee?: { type: string; uuid: string; name: string; avatarSeed?: string | null } | null;
  acceptanceSummary?: {
    total: number;
    required: number;
    passed: number;
    failed: number;
    pending: number;
    requiredPassed: number;
    requiredFailed: number;
    requiredPending: number;
  } | null;
}

/** Task status → dot color mapping (shared by overview-timeline and task-list-view) */
export function getTaskStatusDotColor(status: string): string {
  return TONE_SOLID[toneForTask(status)];
}

// ===== Relative Time Formatting =====

export function formatRelativeTime(dateString: string, t: TranslateFn): string {
  const date = new Date(dateString);
  const now = new Date();
  const diffMs = now.getTime() - date.getTime();
  const diffMins = Math.floor(diffMs / 60000);
  const diffHours = Math.floor(diffMs / 3600000);
  const diffDays = Math.floor(diffMs / 86400000);

  if (diffMins < 1) return t("time.justNow");
  if (diffMins < 60) return t("time.minutesAgo", { minutes: diffMins });
  if (diffHours < 24) return t("time.hoursAgo", { hours: diffHours });
  if (diffDays < 7) return t("time.daysAgo", { days: diffDays });
  return formatDateTime(date);
}

// ===== Derived Status UI Mapping =====

/** Badge colors keyed by derived status */
export const DERIVED_STATUS_COLORS: Record<string, string> = {
  todo: "bg-warning/12 text-warning ",
  in_progress: "bg-info/12 text-info ",
  human_conduct_required: "bg-review/12 text-review ",
  done: "bg-primary/12 text-primary ",
};

/** i18n key mapping for derived status labels (under "ideaTracker.status" namespace) */
export const DERIVED_STATUS_I18N_KEYS: Record<string, string> = {
  todo: "todo",
  in_progress: "inProgress",
  human_conduct_required: "humanConductRequired",
  done: "done",
};

// ===== Badge Hint i18n =====

export const BADGE_HINT_I18N_KEYS: Record<string, string> = {
  open: "open",
  researching: "researching",
  answer_questions: "answerQuestions",
  planning: "planning",
  review_proposal: "reviewProposal",
  building: "building",
  verify_work: "verifyWork",
  done: "done",
};

export function getBadgeHintLabel(badgeHint: BadgeHint, t: TranslateFn): string {
  if (!badgeHint) return "";
  return t(BADGE_HINT_I18N_KEYS[badgeHint] || "open");
}
