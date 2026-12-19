"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { Bot, CheckCircle2, Clock3, Pin } from "lucide-react";
import { authFetch } from "@/lib/auth-client";
import { formatDateTime } from "@/lib/format-date";
import { useProjectQuickAccess } from "@/contexts/project-quick-access-context";
import {
  computeOnlineCount,
  useAgentPresenceOptional,
} from "@/contexts/agent-presence-context";
import { Badge } from "@/components/ui/badge";
import { TONE_SOLID, TONE_TEXT, type StatusTone } from "@/lib/status-tone";
import { Button } from "@/components/ui/button";
import { ProjectLockIndicator } from "@/components/project-lock-indicator";

interface ContinueProject {
  uuid: string;
  name: string;
  visibility?: string;
  groupName: string | null;
  source: "pinned" | "recent";
  updatedAt?: string;
  counts?: {
    ideas: number;
    tasks: number;
    doneTasks: number;
    proposals: number;
  };
}

interface QueueItem {
  type: "proposal" | "task";
  uuid: string;
  title: string;
  projectUuid: string;
  projectName: string;
  waitingSince: string;
  stale: boolean;
}

interface Queue {
  proposals: QueueItem[];
  tasks: QueueItem[];
  counts: { proposals: number; tasks: number };
}

interface ProjectSnapshot {
  uuid: string;
  name: string;
  visibility?: string;
  groupUuid: string | null;
  updatedAt: string;
  counts: {
    ideas: number;
    documents: number;
    tasks: number;
    doneTasks: number;
    proposals: number;
  };
}

function hrefFor(item: QueueItem) {
  return item.type === "proposal"
    ? `/projects/${item.projectUuid}/proposals/${item.uuid}`
    : `/projects/${item.projectUuid}/tasks/${item.uuid}`;
}

export function ProjectsHome({
  projects,
  onOrganize,
}: {
  projects: ProjectSnapshot[];
  onOrganize: () => void;
}) {
  const t = useTranslations("projects.home");
  const tReview = useTranslations("review");
  const { pinned, recent, loaded: quickLoaded } = useProjectQuickAccess();
  const presence = useAgentPresenceOptional();
  const [queue, setQueue] = useState<Queue | null>(null);
  const [queueFailed, setQueueFailed] = useState(false);

  const loadQueue = useCallback(async () => {
    setQueueFailed(false);
    try {
      const res = await authFetch("/api/review-queue", { cache: "no-store" });
      const body = await res.json();
      if (!res.ok || !body.success) throw new Error("failed");
      setQueue(body.data as Queue);
    } catch {
      setQueueFailed(true);
    }
  }, []);

  useEffect(() => {
    void loadQueue();
  }, [loadQueue]);

  const byUuid = useMemo(() => {
    const map = new Map(projects.map((p) => [p.uuid, p]));
    return map;
  }, [projects]);

  const continueItems = useMemo(() => {
    const seen = new Set<string>();
    const rows: ContinueProject[] = [];
    for (const item of pinned) {
      if (seen.has(item.uuid)) continue;
      seen.add(item.uuid);
      const snap = byUuid.get(item.uuid);
      rows.push({
        uuid: item.uuid,
        name: item.name,
        visibility: item.visibility ?? snap?.visibility,
        groupName: item.groupName,
        source: "pinned",
        updatedAt: snap?.updatedAt,
        counts: snap?.counts,
      });
    }
    for (const item of recent) {
      if (seen.has(item.uuid)) continue;
      seen.add(item.uuid);
      const snap = byUuid.get(item.uuid);
      rows.push({
        uuid: item.uuid,
        name: item.name,
        visibility: item.visibility ?? snap?.visibility,
        groupName: item.groupName,
        source: "recent",
        updatedAt: snap?.updatedAt,
        counts: snap?.counts,
      });
    }
    return rows.slice(0, 6);
  }, [pinned, recent, byUuid]);

  const attention = useMemo(() => {
    if (!queue) return [];
    return [...queue.proposals, ...queue.tasks]
      .sort(
        (a, b) =>
          new Date(a.waitingSince).getTime() -
          new Date(b.waitingSince).getTime(),
      )
      .slice(0, 8);
  }, [queue]);

  const onlineCount = presence
    ? computeOnlineCount(presence.connections)
    : 0;
  const onlineAgents = presence
    ? presence.connections
        .filter((c) => c.effectiveStatus === "online")
        .slice(0, 6)
    : [];

  const attentionTotal =
    (queue?.counts.proposals ?? 0) + (queue?.counts.tasks ?? 0);

  return (
    <div className="grid items-start gap-x-8 gap-y-6 xl:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
      <section aria-labelledby="projects-continue">
        <div className="mb-2 flex items-center justify-between gap-3">
          <h2
            id="projects-continue"
            className="text-sm font-semibold text-foreground"
          >
            {t("continueTitle")}
          </h2>
          <Button variant="ghost" size="sm" onClick={onOrganize}>
            {t("browseAll")}
          </Button>
        </div>

        {!quickLoaded ? (
          <div
            className="h-40 animate-pulse rounded-lg bg-secondary"
            aria-hidden
          />
        ) : continueItems.length === 0 ? (
          <div className="rounded-lg border border-dashed border-border bg-card px-4 py-6 text-center">
            <p className="text-sm text-muted-foreground">{t("continueEmpty")}</p>
            <Button
              variant="outline"
              size="sm"
              className="mt-3"
              onClick={onOrganize}
            >
              {t("browseAll")}
            </Button>
          </div>
        ) : (
          <ul className="divide-y divide-border overflow-hidden rounded-lg border border-border bg-card">
            {continueItems.map((item, index) => {
              const progress =
                item.counts && item.counts.tasks > 0
                  ? Math.round(
                      (item.counts.doneTasks / item.counts.tasks) * 100,
                    )
                  : null;
              const tone: StatusTone =
                progress === null
                  ? "neutral"
                  : progress >= 60
                    ? "success"
                    : progress >= 30
                      ? "warning"
                      : "danger";
              return (
                <li key={item.uuid}>
                  <Link
                    href={`/projects/${item.uuid}/dashboard`}
                    className="group flex items-center gap-3 px-4 py-2 transition-colors hover:bg-secondary/50 focus-visible:bg-secondary/50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset"
                  >
                    <div className="flex min-w-0 flex-1 items-center gap-2">
                      <span className="truncate text-sm font-semibold text-foreground">
                        {item.name}
                      </span>
                      <ProjectLockIndicator visibility={item.visibility} />
                      {index === 0 && item.source === "recent" ? (
                        <span className="shrink-0 text-xs text-primary">
                          {t("pickUp")}
                        </span>
                      ) : null}
                      {item.source === "pinned" ? (
                        <span className="inline-flex shrink-0 items-center gap-0.5 text-xs text-primary">
                          <Pin className="h-3 w-3 fill-current" aria-hidden />
                          {t("pinned")}
                        </span>
                      ) : null}
                    </div>
                    <span className="hidden w-32 shrink-0 truncate text-xs text-muted-foreground md:block">
                      {item.groupName ?? t("ungrouped")}
                    </span>
                    {item.counts ? (
                      <span className="hidden shrink-0 items-center gap-3 font-mono text-xs tabular-nums text-muted-foreground lg:flex">
                        <span>
                          {item.counts.ideas} {t("ideas")}
                        </span>
                        <span>
                          {item.counts.tasks} {t("tasks")}
                        </span>
                        <span>
                          {item.counts.proposals} {t("proposals")}
                        </span>
                      </span>
                    ) : null}
                    {progress !== null ? (
                      <span className="flex w-24 shrink-0 items-center gap-2">
                        <span className="h-1.5 flex-1 overflow-hidden rounded-full bg-secondary">
                          <span
                            className={`block h-full ${TONE_SOLID[tone]}`}
                            style={{ width: `${progress}%` }}
                          />
                        </span>
                        <span
                          className={`w-9 text-right font-mono text-xs tabular-nums ${TONE_TEXT[tone]}`}
                        >
                          {progress}%
                        </span>
                      </span>
                    ) : null}
                  </Link>
                </li>
              );
            })}
          </ul>
        )}
      </section>

      <div className="space-y-6">
        <section aria-labelledby="projects-attention">
          <div className="mb-2 flex items-center justify-between gap-3">
            <h2
              id="projects-attention"
              className="text-sm font-semibold text-foreground"
            >
              {t("attentionTitle")}
              {attentionTotal > 0 ? (
                <span className="ml-2 font-mono text-xs font-medium tabular-nums text-primary">
                  {attentionTotal}
                </span>
              ) : null}
            </h2>
            <Button variant="ghost" size="sm" asChild>
              <Link href="/review">{t("openReview")}</Link>
            </Button>
          </div>

          {queueFailed ? (
            <div className="flex flex-wrap items-center gap-3 rounded-lg border border-destructive/30 bg-card px-4 py-3 text-sm text-destructive">
              {tReview("error")}
              <Button
                variant="outline"
                size="sm"
                onClick={() => void loadQueue()}
              >
                {tReview("retry")}
              </Button>
            </div>
          ) : !queue ? (
            <div
              className="h-24 animate-pulse rounded-lg bg-secondary"
              aria-hidden
            />
          ) : attention.length === 0 ? (
            <div className="flex items-center gap-3 rounded-lg border border-border bg-card px-4 py-3 text-sm text-muted-foreground">
              <CheckCircle2 className="h-4 w-4 text-primary" aria-hidden />
              {t("attentionEmpty")}
            </div>
          ) : (
            <ul className="divide-y divide-border overflow-hidden rounded-lg border border-border bg-card">
              {attention.map((item) => (
                <li key={`${item.type}-${item.uuid}`}>
                  <Link
                    href={hrefFor(item)}
                    className="flex items-center gap-3 px-4 py-2 transition-colors hover:bg-secondary/50 focus-visible:bg-secondary/50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset"
                  >
                    <Badge variant="secondary" className="shrink-0 text-xs">
                      {item.type === "proposal"
                        ? t("typeProposal")
                        : t("typeTask")}
                    </Badge>
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-sm font-medium text-foreground">
                        {item.title}
                      </p>
                      <p className="flex items-center gap-3 truncate text-xs text-muted-foreground">
                        <span className="truncate">{item.projectName}</span>
                        <span className="inline-flex shrink-0 items-center gap-1">
                          <Clock3 className="h-3 w-3" aria-hidden />
                          {tReview("waiting", {
                            when: formatDateTime(item.waitingSince),
                          })}
                        </span>
                      </p>
                    </div>
                    {item.stale ? (
                      <Badge variant="destructive" className="shrink-0 text-xs">
                        {tReview("stale")}
                      </Badge>
                    ) : null}
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </section>

        <section aria-labelledby="projects-agents">
          <h2
            id="projects-agents"
            className="mb-2 text-sm font-semibold text-foreground"
          >
            {t("agentsTitle")}
            {presence ? (
              <span className="ml-2 font-mono text-xs font-medium tabular-nums text-muted-foreground">
                {onlineCount}
              </span>
            ) : null}
          </h2>

          {!presence ? (
            <p className="text-sm text-muted-foreground">
              {t("agentsUnavailable")}
            </p>
          ) : onlineAgents.length === 0 ? (
            <div className="flex items-center gap-3 rounded-lg border border-dashed border-border bg-card px-4 py-3 text-sm text-muted-foreground">
              <Bot className="h-4 w-4" aria-hidden />
              {t("agentsEmpty")}
            </div>
          ) : (
            <ul className="flex flex-wrap gap-2">
              {onlineAgents.map((c) => (
                <li
                  key={c.uuid}
                  className="inline-flex items-center gap-2 rounded-md border border-border bg-card px-2.5 py-1.5 text-sm"
                >
                  <Bot className="h-3.5 w-3.5 text-primary" aria-hidden />
                  <span className="font-medium text-foreground">
                    {c.agentName ?? t("agentFallback")}
                  </span>
                  {c.host ? (
                    <span className="font-mono text-xs text-muted-foreground">
                      {c.host}
                    </span>
                  ) : null}
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
    </div>
  );
}
