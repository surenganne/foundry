// src/app/(dashboard)/projects/[uuid]/activity/page.tsx
// Server Component - UUID obtained from URL

import { getTranslations } from "next-intl/server";
import { Monitor, Settings } from "lucide-react";
import { UserIdentityAvatar as UserAvatar } from "@/components/user-identity-avatar";
import { FormattedDateTime } from "@/components/formatted-date-time";
import { apiCall } from "@/lib/api-client";
import { requireProjectPageAccess } from "../access-guard";
import { AnimatedEmptyState } from "@/components/animated-empty-state";
import Link from "next/link";
import { projectEntityHref } from "@/lib/project-entity-href";
import { Button } from "@/components/ui/button";
import { ProjectPageShell } from "@/components/project-page-shell";

interface FeedRow {
  uuid: string;
  targetType: string;
  targetUuid: string;
  action: string;
  actorType: string;
  actorName: string;
  actorUuid: string;
  actorAvatarSeed?: string | null;
  value: unknown;
  createdAt: string;
}

interface ActivityWithActor {
  uuid: string;
  targetType: string;
  targetUuid: string;
  action: string;
  value: unknown;
  createdAt: Date;
  actorName: string;
  actorType: string;
  actorUuid: string | null;
  avatarSeed?: string | null;
  isAgent: boolean;
}

const actionConfig: Record<string, { i18nKey: string; color: string }> = {
  created: { i18nKey: "activity.actionCreated", color: "text-success " },
  updated: { i18nKey: "activity.actionUpdated", color: "text-info " },
  approved: { i18nKey: "activity.actionApproved", color: "text-success " },
  rejected: { i18nKey: "activity.actionRejected", color: "text-destructive " },
  claimed: { i18nKey: "activity.actionClaimed", color: "text-review " },
  completed: { i18nKey: "activity.actionCompleted", color: "text-primary " },
};

const entityTypeConfig: Record<string, { i18nKey: string; color: string }> = {
  idea: { i18nKey: "activity.entityIdea", color: "bg-warning/12 text-warning " },
  proposal: { i18nKey: "activity.entityProposal", color: "bg-review/12 text-review " },
  task: { i18nKey: "activity.entityTask", color: "bg-info/12 text-info " },
  document: { i18nKey: "activity.entityDocument", color: "bg-success/12 text-success " },
  project: { i18nKey: "activity.entityProject", color: "bg-warning/12 text-warning " },
};

function formatRelativeOrNull(date: Date, t: Awaited<ReturnType<typeof getTranslations>>): string | null {
  const now = new Date();
  const diff = now.getTime() - date.getTime();
  const minutes = Math.floor(diff / 60000);
  const hours = Math.floor(diff / 3600000);
  const days = Math.floor(diff / 86400000);

  if (minutes < 1) return t("time.justNow");
  if (minutes < 60) return t("time.minutesAgo", { minutes });
  if (hours < 24) return t("time.hoursAgo", { hours });
  if (days < 7) return t("time.daysAgo", { days });
  return null;
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
function groupByDate(activities: ActivityWithActor[], t: any): Record<string, ActivityWithActor[]> {
  const groups: Record<string, ActivityWithActor[]> = {};

  activities.forEach((activity) => {
    const date = new Date(activity.createdAt);
    const today = new Date();
    const yesterday = new Date(today);
    yesterday.setDate(yesterday.getDate() - 1);

    let key: string;
    if (date.toDateString() === today.toDateString()) {
      key = t("time.today");
    } else if (date.toDateString() === yesterday.toDateString()) {
      key = t("time.yesterday");
    } else {
      key = date.toLocaleDateString("en-US", { weekday: "long", month: "long", day: "numeric" });
    }

    if (!groups[key]) {
      groups[key] = [];
    }
    groups[key].push(activity);
  });

  return groups;
}

interface PageProps {
  params: Promise<{ uuid: string }>;
}

export default async function ActivityPage({ params }: PageProps) {
  const { uuid: projectUuid } = await params;
  const t = await getTranslations();

  // Access gate: unauthenticated → /login, no project access → 404
  await requireProjectPageAccess(projectUuid);

  // Latest activities with actor names already resolved by the API
  const res = await apiCall<FeedRow[]>(`/projects/${projectUuid}/activity/feed`);
  if (!res.ok) {
    return (
      <ProjectPageShell title={<h1>{t("activity.title")}</h1>}>
        <div role="alert" className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-destructive/40 bg-destructive/12 px-4 py-3 text-sm text-destructive">
          <p>{t("activity.loadError")}</p>
          <Button asChild variant="outline" size="sm">
            <Link href={`/projects/${projectUuid}/activity`}>{t("activity.retry")}</Link>
          </Button>
        </div>
      </ProjectPageShell>
    );
  }

  const activities: ActivityWithActor[] = res.data.map((activity) => {
    const known = ["user", "agent", "super_admin"].includes(activity.actorType);
    return {
      uuid: activity.uuid,
      actorType: activity.actorType,
      targetType: activity.targetType,
      targetUuid: activity.targetUuid,
      action: activity.action,
      value: activity.value,
      createdAt: new Date(activity.createdAt),
      actorName: known ? activity.actorName || t("common.unknown") : t("common.system"),
      actorUuid: known ? activity.actorUuid : null,
      avatarSeed: activity.actorAvatarSeed ?? null,
      isAgent: activity.actorType === "agent",
    };
  });

  const groupedActivities = groupByDate(activities, t);

  return (
    <ProjectPageShell
      title={<h1>{t("activity.title")}</h1>}
      description={t("activity.subtitle")}
    >
      {activities.length === 0 ? (
        <AnimatedEmptyState>
          <div className="flex items-center gap-3 rounded-lg border border-dashed border-border bg-card px-4 py-4">
            <Monitor className="h-5 w-5 shrink-0 text-muted-foreground" aria-hidden />
            <div className="min-w-0">
              <h2 className="text-sm font-medium text-foreground">{t("activity.noActivity")}</h2>
              <p className="text-sm text-muted-foreground">{t("activity.noActivityDesc")}</p>
            </div>
          </div>
        </AnimatedEmptyState>
      ) : (
        <div className="space-y-5">
          {Object.entries(groupedActivities).map(([dateLabel, items]) => (
            <section key={dateLabel} aria-label={dateLabel}>
              <h2 className="mb-1.5 text-xs font-medium text-muted-foreground">{dateLabel}</h2>
              <ul className="divide-y divide-border overflow-hidden rounded-lg border border-border bg-card">
                {items.map((activity) => {
                  const actionConf = actionConfig[activity.action] || actionConfig.updated;
                  const entityConf = entityTypeConfig[activity.targetType] || entityTypeConfig.project;
                  const href = projectEntityHref(projectUuid, activity.targetType, activity.targetUuid);
                  const rowClass = "flex min-h-10 items-center gap-3 px-3 py-1.5 text-sm";
                  const title =
                    activity.value && typeof activity.value === "object" && "title" in (activity.value as object)
                      ? String((activity.value as { title: string }).title)
                      : null;
                  const inner = (
                    <>
                      <span
                        className={`flex h-6 w-6 shrink-0 items-center justify-center overflow-hidden rounded-full ${activity.isAgent ? "bg-primary/10" : "bg-secondary"}`}
                      >
                        {activity.isAgent ? (
                          <Monitor className="h-3.5 w-3.5 text-primary" aria-hidden />
                        ) : activity.actorType === "user" && activity.actorUuid ? (
                          <UserAvatar userUuid={activity.actorUuid} name={activity.actorName} avatarSeed={activity.avatarSeed} size={24} decorative />
                        ) : (
                          <Settings className="h-3.5 w-3.5 text-muted-foreground" aria-hidden />
                        )}
                      </span>
                      <span className="max-w-40 shrink-0 truncate font-medium text-foreground">{activity.actorName}</span>
                      <span className={`shrink-0 ${actionConf.color}`}>{t(actionConf.i18nKey)}</span>
                      <span className={`shrink-0 rounded px-1.5 py-0.5 text-xs font-medium ${entityConf.color}`}>
                        {t(entityConf.i18nKey)}
                      </span>
                      <span className="min-w-0 flex-1 truncate text-muted-foreground">{title}</span>
                      <span className="shrink-0 whitespace-nowrap text-xs tabular-nums text-muted-foreground">
                        {formatRelativeOrNull(activity.createdAt, t) ?? <FormattedDateTime date={activity.createdAt} />}
                      </span>
                    </>
                  );

                  return (
                    <li key={activity.uuid}>
                      {href ? (
                        <Link
                          href={href}
                          className={`${rowClass} transition-colors hover:bg-secondary/60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring`}
                        >
                          {inner}
                        </Link>
                      ) : (
                        <div className={rowClass}>{inner}</div>
                      )}
                    </li>
                  );
                })}
              </ul>
            </section>
          ))}
        </div>
      )}
    </ProjectPageShell>
  );
}