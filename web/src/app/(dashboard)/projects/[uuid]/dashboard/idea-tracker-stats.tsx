"use client";

// src/app/(dashboard)/projects/[uuid]/dashboard/idea-tracker-stats.tsx
// IdeaTracker Stats Tab — Summary line, Task Pipeline, Recent Activity

import { useEffect, useState, useCallback } from "react";
import { TONE_SOLID } from "@/lib/status-tone";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { useRealtimeEntityTypeEvent } from "@/contexts/realtime-context";
import { formatRelativeTime } from "./utils";
import { Loader2 } from "lucide-react";

interface ProjectStats {
  ideas: { total: number; open: number };
  tasks: { total: number; inProgress: number; todo: number; toVerify: number; done: number };
  proposals: { total: number; pending: number };
  documents: { total: number };
}

interface ActivityItem {
  uuid: string;
  targetType: string;
  action: string;
  actorName: string;
  createdAt: string;
}

interface StatsData {
  stats: ProjectStats;
  recentActivities: ActivityItem[];
}

const pipelineColors = [
  { key: "todo", bg: TONE_SOLID.warning },
  { key: "inProgress", bg: TONE_SOLID.success },
  { key: "toVerify", bg: TONE_SOLID.review },
  { key: "done", bg: TONE_SOLID.accent },
] as const;

interface IdeaTrackerStatsProps {
  projectUuid: string;
  initialData?: StatsData;
}

export function IdeaTrackerStats({ projectUuid, initialData }: IdeaTrackerStatsProps) {
  const tRoot = useTranslations();
  const t = useTranslations("ideaTracker");
  const [data, setData] = useState<StatsData | null>(initialData ?? null);
  const [loading, setLoading] = useState(!initialData);

  const fetchStats = useCallback(async () => {
    try {
      const res = await fetch(`/api/projects/${projectUuid}/stats`);
      if (!res.ok) return;
      const json = await res.json();
      if (json.success) {
        setData(json.data);
      }
    } finally {
      setLoading(false);
    }
  }, [projectUuid]);

  // Only fetch on mount if no initial data was provided
  useEffect(() => {
    if (!initialData) fetchStats();
  }, [fetchStats, initialData]);

  // Live refresh when ideas/tasks/proposals/documents change
  useRealtimeEntityTypeEvent(["idea", "task", "proposal", "document"], fetchStats);

  // Recover if SSR passed a mis-shaped /stats envelope (double-wrapped).
  useEffect(() => {
    if (!data) return;
    if (data.stats && typeof data.stats === "object" && "ideas" in data.stats) return;
    setLoading(true);
    void fetchStats();
  }, [data, fetchStats]);

  if (loading) {
    return (
      <div className="flex items-center justify-center py-20">
        <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
      </div>
    );
  }

  if (!data) {
    return null;
  }

  const { stats, recentActivities } = data;
  if (!stats || typeof stats !== "object" || !("ideas" in stats)) {
    return (
      <div className="flex items-center justify-center py-20">
        <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
      </div>
    );
  }

  // One quiet summary line: figure + label, each linking to its section.
  const summary = [
    { label: t("stats.totalIdeas"), value: stats.ideas.total, note: stats.ideas.open > 0 ? t("stats.openCount", { count: stats.ideas.open }) : null, href: `/projects/${projectUuid}/dashboard` },
    { label: t("stats.totalTasks"), value: stats.tasks.total, note: stats.tasks.inProgress > 0 ? t("stats.activeCount", { count: stats.tasks.inProgress }) : null, href: `/projects/${projectUuid}/tasks` },
    { label: t("stats.totalProposals"), value: stats.proposals.total, note: stats.proposals.pending > 0 ? t("stats.pendingCount", { count: stats.proposals.pending }) : null, href: `/projects/${projectUuid}/proposals` },
    { label: t("stats.totalDocuments"), value: stats.documents.total, note: null, href: `/projects/${projectUuid}/documents` },
  ];

  const pipelineCounts = [stats.tasks.todo, stats.tasks.inProgress, stats.tasks.toVerify, stats.tasks.done];
  const pipelineTotal = stats.tasks.total;

  const pipelineLegend = [
    { label: t("stats.todoCount", { count: stats.tasks.todo }), color: TONE_SOLID.warning },
    { label: t("stats.inProgressCount", { count: stats.tasks.inProgress }), color: TONE_SOLID.success },
    { label: t("stats.toVerifyCount", { count: stats.tasks.toVerify }), color: TONE_SOLID.review },
    { label: t("stats.doneCount", { count: stats.tasks.done }), color: TONE_SOLID.accent },
  ];

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-baseline gap-x-6 gap-y-1 text-sm text-muted-foreground">
        {summary.map((item) => (
          <Link key={item.label} href={item.href} className="rounded-sm hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
            <span className="text-base font-semibold tabular-nums text-foreground">{item.value}</span>{" "}
            {item.label}
            {item.note ? <span className="ml-1.5 text-xs">{item.note}</span> : null}
          </Link>
        ))}
      </div>

      <div className="grid min-h-0 gap-3 lg:grid-cols-2">
        <section className="flex flex-col rounded-lg border border-border bg-card p-4">
          <div className="mb-3 flex items-center justify-between">
            <h2 className="text-sm font-semibold text-foreground">{t("stats.taskPipeline")}</h2>
            <span className="text-xs tabular-nums text-muted-foreground">{t("stats.totalCount", { count: pipelineTotal })}</span>
          </div>
          {pipelineTotal > 0 ? (
            <>
              <div className="mb-3 flex h-2 w-full overflow-hidden rounded-full bg-secondary">
                {pipelineCounts.map((count, i) =>
                  count > 0 ? (
                    <div
                      key={pipelineColors[i].key}
                      className={`h-full ${pipelineColors[i].bg}`}
                      style={{ width: `${(count / pipelineTotal) * 100}%` }}
                    />
                  ) : null
                )}
              </div>
              <div className="flex flex-wrap gap-x-5 gap-y-1">
                {pipelineLegend.map((item) => (
                  <div key={item.color} className="flex items-center gap-1.5">
                    <div className={`h-2 w-2 rounded-sm ${item.color}`} aria-hidden="true" />
                    <span className="text-xs tabular-nums text-muted-foreground">{item.label}</span>
                  </div>
                ))}
              </div>
            </>
          ) : (
            <div className="flex flex-1 items-center justify-center py-6 text-sm text-muted-foreground">
              {t("stats.noTasks")}
            </div>
          )}
        </section>

        <section className="flex flex-col rounded-lg border border-border bg-card p-4">
          <div className="mb-1 flex items-center justify-between">
            <h2 className="text-sm font-semibold text-foreground">{t("stats.recentActivity")}</h2>
            <Link href={`/projects/${projectUuid}/activity`} className="text-xs font-medium text-primary hover:underline">
              {t("stats.viewAll")}
            </Link>
          </div>
          {recentActivities.length > 0 ? (
            <div className="flex flex-col">
              {recentActivities.map((activity, i) => (
                <div key={activity.uuid} className={`flex items-baseline justify-between gap-3 py-2 ${i < recentActivities.length - 1 ? "border-b border-border" : ""}`}>
                  <p className="min-w-0 truncate text-sm text-foreground">
                    {activity.actorName} {activity.action}
                  </p>
                  <span className="shrink-0 text-xs text-muted-foreground">
                    {formatRelativeTime(activity.createdAt, tRoot)}
                  </span>
                </div>
              ))}
            </div>
          ) : (
            <div className="flex flex-1 items-center justify-center py-6 text-sm text-muted-foreground">
              {t("stats.noActivity")}
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
