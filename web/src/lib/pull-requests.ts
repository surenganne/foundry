// Types shared by the task detail panel and the review queue for GitHub pull-request evidence.
export type PrChecks = "passing" | "failing" | "pending" | "none";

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
  url: string;
  headBranch: string;
  authorLogin: string;
}

export interface PullRequestSummary {
  count: number;
  merged: boolean;
  checks: PrChecks;
}

export const CHECKS_VARIANT = { passing: "secondary", failing: "destructive", pending: "outline", none: "outline" } as const;
