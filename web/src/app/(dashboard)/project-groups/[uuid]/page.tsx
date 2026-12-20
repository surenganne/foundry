"use client";

import { useEffect, useState } from "react";
import { useParams } from "next/navigation";
import { useRouter } from "@/hooks/use-progress-router";
import { useTranslations } from "next-intl";
import Link from "next/link";
import { Card } from "@/components/ui/card";
import { TONE_SOLID } from "@/lib/status-tone";
import { Button } from "@/components/ui/button";
import { ArrowLeft, Folder, Settings, Plus } from "lucide-react";
import { ProjectPageShell } from "@/components/project-page-shell";
import { projectEntityHref } from "@/lib/project-entity-href";
import { authFetch } from "@/lib/auth-client";
import { ManageProjectGroupDialog } from "@/components/manage-project-group-dialog";
import { CreateProjectDialog } from "@/components/create-project-dialog";
import { getProjectInitials, getProjectIconColor, projectIconStyle } from "@/lib/project-colors";
import { formatDateTime } from "@/lib/format-date";
import { ProjectLockIndicator } from "@/components/project-lock-indicator";
import { GroupActivityLabel } from "@/components/group-activity-label";

// ── Types ──────────────────────────────────────────────────────
interface GroupDashboardData {
  group: {
    uuid: string;
    name: string;
    description: string | null;
    visibility?: "public" | "private";
    accessLevel?: "viewer" | "editor" | "admin";
    explicitRole?: "viewer" | "editor" | "admin" | null;
    canManage?: boolean;
    canCreateProject?: boolean;
    accessInitialized?: boolean;
  };
  stats: {
    projectCount: number;
    totalTasks: number;
    completedTasks: number;
    completionRate: number;
    openIdeas: number;
    activeProposals: number;
  };
  projects: {
    uuid: string;
    name: string;
    visibility?: string;
    taskCount: number;
    completionRate: number;
  }[];
  recentActivity: {
    uuid: string;
    projectUuid: string;
    projectName: string;
    targetType: string;
    targetUuid: string;
    action: string;
    value: unknown;
    actorType: string;
    actorUuid: string;
    createdAt: string;
  }[];
}

// ── Helpers ────────────────────────────────────────────────────
// Shared column template so the header row and project rows align.
const PROJECT_COLS = "grid-cols-[minmax(0,1fr)_3.5rem_9rem] sm:grid-cols-[minmax(0,1fr)_4rem_10rem]";

function formatRelativeTime(dateStr: string, t: ReturnType<typeof useTranslations>): string {
  const now = Date.now();
  const diff = now - new Date(dateStr).getTime();
  const minutes = Math.floor(diff / 60000);
  if (minutes < 1) return t("time.justNow");
  if (minutes < 60) return t("time.minutesAgo", { minutes });
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return t("time.hoursAgo", { hours });
  const days = Math.floor(hours / 24);
  if (days < 7) return t("time.daysAgo", { days });
  return formatDateTime(dateStr);
}

// ── Component ──────────────────────────────────────────────────
export default function ProjectGroupDashboardPage() {
  const params = useParams<{ uuid: string }>();
  const router = useRouter();
  const t = useTranslations();

  const [data, setData] = useState<GroupDashboardData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [showManage, setShowManage] = useState(false);
  const [showCreateProject, setShowCreateProject] = useState(false);

  const fetchDashboard = async () => {
    try {
      const [res, groupRes] = await Promise.all([
        authFetch(`/api/project-groups/${params.uuid}/dashboard`),
        authFetch(`/api/project-groups/${params.uuid}`),
      ]);
      if (!res.ok) {
        if (res.status === 404) {
          router.push("/projects");
          return;
        }
        setError(t("common.genericError"));
        return;
      }
      const json = await res.json();
      const groupJson = await groupRes.json();
      if (json.success && groupRes.ok && groupJson.success) {
        setError(null);
        setData({ ...json.data, group: { ...json.data.group, ...groupJson.data } });
      } else {
        setError(t("common.genericError"));
      }
    } catch {
      setError(t("common.genericError"));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    fetchDashboard();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [params.uuid]);

  if (loading) {
    return (
      <div className="mx-auto w-full max-w-[1680px] px-4 py-4 md:px-6 lg:px-8" aria-busy="true">
        <span role="status" className="sr-only">{t("common.loading")}</span>
        <div className="mb-4 h-8 w-56 animate-pulse rounded-md bg-secondary" aria-hidden />
        <div className="flex flex-col gap-6 lg:flex-row" aria-hidden>
          <div className="h-64 flex-1 animate-pulse rounded-lg bg-secondary" />
          <div className="h-64 animate-pulse rounded-lg bg-secondary lg:w-[380px]" />
        </div>
      </div>
    );
  }

  if (error || !data) {
    return (
      <div role="alert" className="flex h-full flex-col items-center justify-center gap-3">
        <span className="text-sm text-muted-foreground">{error || t("common.genericError")}</span>
        <Button
          variant="outline"
          size="sm"
          onClick={() => {
            setLoading(true);
            void fetchDashboard();
          }}
        >
          {t("common.retry")}
        </Button>
      </div>
    );
  }

  const { group, stats, projects, recentActivity } = data;

  const figures = [
    { label: t("groupDashboard.statProjects"), value: stats.projectCount },
    { label: t("groupDashboard.statTotalTasks"), value: stats.totalTasks },
    { label: t("groupDashboard.statCompletionRate"), value: `${stats.completionRate}%` },
    { label: t("groupDashboard.statOpenIdeas"), value: stats.openIdeas },
    { label: t("groupDashboard.statActiveProposals"), value: stats.activeProposals },
  ];

  return (
    <ProjectPageShell
      contentClassName="flex flex-col gap-4"
      title={
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <Link
            href="/projects"
            className="flex w-fit items-center gap-1 rounded-sm text-xs font-normal text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            <ArrowLeft className="h-3.5 w-3.5" aria-hidden />
            {t("nav.projects")}
          </Link>
          <h1 className="flex flex-wrap items-center gap-2">
            <span className="min-w-0 [overflow-wrap:anywhere]">{group.name}</span>
            <ProjectLockIndicator kind="group" visibility={group.visibility} showLabel />
          </h1>
        </div>
      }
      description={t("groupDashboard.subtitle", { count: stats.projectCount })}
      actions={
        (group.canManage || group.explicitRole) && (
          <Button variant="outline" size="sm" onClick={() => setShowManage(true)} className="gap-2">
            <Settings className="h-3.5 w-3.5 text-muted-foreground" aria-hidden />
            {t(group.canManage ? "projectGroups.manageGroup" : "projectGroups.viewMembers")}
          </Button>
        )
      }
    >
      {/* Quiet summary strip */}
      <dl className="flex flex-wrap gap-x-6 gap-y-1 rounded-lg border border-border bg-card px-4 py-2">
        {figures.map((f) => (
          <div key={f.label} className="flex items-baseline gap-2">
            <dd className="text-base font-semibold tabular-nums text-foreground">{f.value}</dd>
            <dt className="text-xs text-muted-foreground">{f.label}</dt>
          </div>
        ))}
      </dl>

      {/* Content Columns */}
      <div className="flex min-h-0 flex-1 flex-col gap-4 lg:flex-row lg:items-start">
        {/* Left: Projects in this group */}
        <div className="flex min-w-0 flex-1 flex-col gap-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-sm font-semibold text-foreground">
              {t("groupDashboard.projectsInGroup")}
            </h2>
            {group.canCreateProject && <Button
              size="sm"
              onClick={() => setShowCreateProject(true)}
              className="gap-1.5"
            >
              <Plus className="h-3.5 w-3.5" />
              {t("groupDashboard.newProject")}
            </Button>}
          </div>

          <div className={projects.length > 0 ? "flex flex-col divide-y divide-border overflow-hidden rounded-lg border border-border bg-card" : "flex flex-col"}>
            {projects.length > 0 ? (
              <>
                <div className={`grid ${PROJECT_COLS} items-center gap-3 bg-secondary/40 px-4 py-1.5 text-xs text-muted-foreground`}>
                  <span>{t("projects.nameColumn")}</span>
                  <span className="text-right">{t("projects.tasks")}</span>
                  <span>{t("projects.taskProgress")}</span>
                </div>
                {projects.map((project) => {
                  const initials = getProjectInitials(project.name);
                  const iconColor = getProjectIconColor(project.name);
                  const pct = Math.min(100, Math.max(0, project.completionRate));
                  return (
                    <Link
                      key={project.uuid}
                      href={`/projects/${project.uuid}/dashboard`}
                      className={`grid ${PROJECT_COLS} items-center gap-3 px-4 py-2 transition-colors hover:bg-secondary focus-visible:bg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring`}
                    >
                      <div className="flex min-w-0 items-center gap-2.5">
                        <div
                          className="project-icon flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-xs font-bold"
                          style={projectIconStyle(iconColor)}
                        >
                          {initials}
                        </div>
                        <p className="flex min-w-0 items-center gap-1.5 text-sm font-medium text-foreground">
                          <span className="min-w-0 [overflow-wrap:anywhere]">{project.name}</span>
                          <ProjectLockIndicator visibility={project.visibility} />
                        </p>
                      </div>
                      <span className="text-right text-sm tabular-nums text-muted-foreground">
                        {project.taskCount}
                      </span>
                      <div className="flex items-center gap-2">
                        <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-secondary" aria-hidden>
                          <div
                            className={`h-full ${TONE_SOLID[project.completionRate >= 100 ? "accent" : "success"]}`}
                            style={{ width: `${pct}%` }}
                          />
                        </div>
                        <span className="w-9 text-right text-xs tabular-nums text-muted-foreground">
                          {project.completionRate}%
                        </span>
                      </div>
                    </Link>
                  );
                })}
              </>
            ) : (
              <div className="flex flex-col items-center justify-center rounded-lg border border-dashed border-border bg-background px-8 py-8">
                <Folder className="mb-2 h-6 w-6 text-muted-foreground/50" aria-hidden />
                <p className="text-sm font-medium text-muted-foreground">
                  {t("groupDashboard.noProjects")}
                </p>
                <p className="mt-1 text-xs text-muted-foreground">
                  {t("groupDashboard.noProjectsHint")}
                </p>
              </div>
            )}
          </div>
        </div>

        {/* Right: Recent Activity */}
        <div className="flex w-full flex-col gap-2 lg:w-[380px] lg:shrink-0 2xl:w-[440px]">
          <h2 className="text-sm font-semibold text-foreground">
            {t("dashboard.recentActivity")}
          </h2>

          <Card className="flex flex-col overflow-hidden rounded-lg border-border bg-card !gap-0 !py-0 shadow-none">
            {recentActivity.length > 0 ? (
              recentActivity.slice(0, 8).map((activity, i) => {
                const href = projectEntityHref(activity.projectUuid, activity.targetType, activity.targetUuid);
                const label = (
                  <GroupActivityLabel targetType={activity.targetType} action={activity.action} />
                );
                return (
                  <div
                    key={activity.uuid}
                    className={`flex items-start gap-3 px-4 py-2.5 ${
                      i < Math.min(recentActivity.length, 8) - 1
                        ? "border-b border-border"
                        : ""
                    }`}
                  >
                    <div className="min-w-0 flex-1">
                      <p className="text-xs leading-[1.4] text-foreground">
                        {href ? (
                          <Link href={href} className="hover:underline focus-visible:underline">
                            {label}
                          </Link>
                        ) : (
                          label
                        )}
                      </p>
                      <p className="mt-0.5 flex flex-wrap gap-x-3 [overflow-wrap:anywhere] text-xs text-muted-foreground">
                        <span>{activity.projectName}</span>
                        <span>{formatRelativeTime(activity.createdAt, t)}</span>
                      </p>
                    </div>
                  </div>
                );
              })
            ) : (
              <div className="flex items-center justify-center p-8">
                <p className="text-[13px] text-muted-foreground">
                  {t("dashboard.noRecentActivity")}
                </p>
              </div>
            )}
          </Card>
        </div>
      </div>
      {/* Create Project Dialog */}
      <CreateProjectDialog
        open={showCreateProject}
        onOpenChange={setShowCreateProject}
        groupUuid={group.uuid}
        groupName={group.name}
        groupVisibility={group.visibility}
        canCreateProject={group.canCreateProject === true}
        onCreated={() => {
          fetchDashboard();
        }}
      />

      {/* Manage Group Dialog */}
      <ManageProjectGroupDialog
        open={showManage}
        onOpenChange={setShowManage}
        groupUuid={group.uuid}
        groupName={group.name}
        groupDescription={group.description}
        projectCount={stats.projectCount}
        onUpdated={() => {
          fetchDashboard();
        }}
      />
    </ProjectPageShell>
  );
}
