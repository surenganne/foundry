// Types shared by the task detail panel and the review queue for GitHub pull-request evidence.
export type PrChecks = "passing" | "failing" | "pending" | "none";

export type PrReviews = "approved" | "changes_requested" | "none";

export interface TaskPullRequest {
  uuid: string;
  taskUuid: string;
  repo: string;
  number: number;
  title: string;
  state: "open" | "closed";
  merged: boolean;
  draft: boolean;
  checks: PrChecks;
  reviews: PrReviews;
  url: string;
  headBranch: string;
  authorLogin: string;
}

export interface PullRequestSummary {
  count: number;
  merged: boolean;
  checks: PrChecks;
  reviews: PrReviews;
}

export const CHECKS_VARIANT = { passing: "secondary", failing: "destructive", pending: "outline", none: "outline" } as const;
export const REVIEWS_VARIANT = { approved: "secondary", changes_requested: "destructive", none: "outline" } as const;
