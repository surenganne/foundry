"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { authFetch } from "@/lib/auth-client";
import { formatDateTime } from "@/lib/format-date";
import { Button } from "@/components/ui/button";
import { TONE_BADGE, type StatusTone } from "@/lib/status-tone";
import { ProjectPageShell } from "@/components/project-page-shell";
import { type PullRequestSummary } from "@/lib/pull-requests";

interface QueueItem {
  type: "proposal" | "task";
  uuid: string;
  title: string;
  projectUuid: string;
  projectName: string;
  waitingSince: string;
  stale: boolean;
  pullRequests?: PullRequestSummary;
}
interface Queue {
  proposals: QueueItem[];
  tasks: QueueItem[];
  counts: { proposals: number; tasks: number };
}

const CHECKS_TONE: Record<string, StatusTone> = { passing: "success", failing: "danger", pending: "warning" };
const REVIEWS_TONE: Record<string, StatusTone> = { approved: "success", changes_requested: "danger" };

const Pill = ({ tone, children }: { tone: StatusTone; children: React.ReactNode }) => (
  <span className={`inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium ${TONE_BADGE[tone]}`}>{children}</span>
);

// Shared column template: title, project, waiting, PR/checks/review state.
const COLS = "md:grid-cols-[minmax(0,2fr)_minmax(0,1fr)_13rem_minmax(0,1.6fr)]";

const hrefFor = (i: QueueItem) =>
  i.type === "proposal" ? `/projects/${i.projectUuid}/proposals/${i.uuid}` : `/projects/${i.projectUuid}/tasks/${i.uuid}`;

export default function ReviewQueuePage() {
  const t = useTranslations("review");
  const tPr = useTranslations("pullRequests");
  const tc = useTranslations("common");
  const [queue, setQueue] = useState<Queue | null>(null);
  const [failed, setFailed] = useState(false);

  const load = useCallback(async () => {
    setFailed(false);
    try {
      const res = await authFetch("/api/review-queue", { cache: "no-store" });
      const body = await res.json();
      if (!res.ok || !body.success) throw new Error("failed");
      setQueue(body.data as Queue);
    } catch {
      setFailed(true);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const section = (title: string, items: QueueItem[], total: number, empty: string) => (
    <section className="mb-6">
      <h2 className="mb-2 flex items-baseline gap-2 text-sm font-semibold text-foreground">
        {title}
        <span className="rounded-full bg-secondary px-2 py-0.5 text-xs font-medium tabular-nums text-muted-foreground">{total}</span>
      </h2>
      {items.length === 0 ? (
        <p className="rounded-lg border border-dashed border-border px-4 py-5 text-center text-sm text-muted-foreground">{empty}</p>
      ) : (
        <div className="flex flex-col">
          <div className="overflow-hidden rounded-lg border border-border bg-card">
            <div className={`hidden gap-4 border-b border-border bg-secondary/40 px-4 py-1.5 text-xs text-muted-foreground md:grid ${COLS}`}>
              <span>{t("titleColumn")}</span>
              <span>{t("projectColumn")}</span>
              <span>{t("waitingColumn")}</span>
              <span>{t("stateColumn")}</span>
            </div>
            <div className="flex flex-col divide-y divide-border">
              {items.map((i) => (
                <Link
                  key={i.uuid}
                  href={hrefFor(i)}
                  className={`flex flex-col gap-1 px-4 py-2 transition-colors hover:bg-secondary focus-visible:bg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring md:grid md:items-center md:gap-4 ${COLS}`}
                >
                  <div className="min-w-0 text-sm font-medium text-foreground [overflow-wrap:anywhere]">{i.title}</div>
                  <div className="min-w-0 truncate text-xs text-muted-foreground md:text-sm">{i.projectName}</div>
                  <div className="text-xs tabular-nums text-muted-foreground">
                    {t("waiting", { when: formatDateTime(i.waitingSince) })}
                  </div>
                  <div className="flex flex-wrap items-center gap-1.5">
                    {i.stale && <Pill tone="danger">{t("stale")}</Pill>}
                    {i.pullRequests && i.pullRequests.count > 0 && (
                      <>
                        <Pill tone="neutral">{t("pullRequests", { count: i.pullRequests.count })}</Pill>
                        {i.pullRequests.merged && <Pill tone="accent">{t("pullRequestMerged")}</Pill>}
                        {i.pullRequests.checks !== "none" && (
                          <Pill tone={CHECKS_TONE[i.pullRequests.checks] ?? "neutral"}>
                            {tPr(`checks.${i.pullRequests.checks}`)}
                          </Pill>
                        )}
                        {i.pullRequests.reviews !== "none" && (
                          <Pill tone={REVIEWS_TONE[i.pullRequests.reviews] ?? "neutral"}>
                            {tPr(`reviews.${i.pullRequests.reviews}`)}
                          </Pill>
                        )}
                      </>
                    )}
                  </div>
                </Link>
              ))}
            </div>
          </div>
          {total > items.length && (
            <p className="mt-2 text-xs text-muted-foreground">{t("showing", { shown: items.length, total })}</p>
          )}
        </div>
      )}
    </section>
  );

  return (
    <ProjectPageShell title={<h1>{t("title")}</h1>} description={t("subtitle")}>
      {failed ? (
        <div role="alert" className="flex items-center gap-3 rounded-lg border border-destructive/40 bg-card px-4 py-3 text-sm text-destructive">
          {t("error")}
          <Button variant="outline" size="sm" onClick={() => void load()}>
            {t("retry")}
          </Button>
        </div>
      ) : queue ? (
        <>
          {section(t("proposals"), queue.proposals, queue.counts.proposals, t("emptyProposals"))}
          {section(t("tasks"), queue.tasks, queue.counts.tasks, t("emptyTasks"))}
        </>
      ) : (
        <div aria-busy="true">
          <p role="status" className="sr-only">{tc("loading")}</p>
          <div className="space-y-3" aria-hidden>
            <div className="h-28 animate-pulse rounded-lg bg-secondary" />
            <div className="h-28 animate-pulse rounded-lg bg-secondary" />
          </div>
        </div>
      )}
    </ProjectPageShell>
  );
}
