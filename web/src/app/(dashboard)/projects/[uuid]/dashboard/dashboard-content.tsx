// Shared Server Component for /dashboard and /dashboard/[ideaUuid]

import { Suspense } from "react";
import { getTranslations } from "next-intl/server";
import { getDashboardData } from "./dashboard-data";
import { IdeaTracker } from "./idea-tracker";
import { CollapsibleMarkdown } from "@/components/collapsible-markdown";
import { ProjectCwdSummary } from "./project-cwd-summary";
import { ProjectPageShell } from "@/components/project-page-shell";

interface DashboardContentProps {
  projectUuid: string;
  initialSelectedIdeaUuid?: string;
}

export async function DashboardContent({ projectUuid, initialSelectedIdeaUuid }: DashboardContentProps) {
  const t = await getTranslations();
  const { project, trackerData, stats, activities, currentUserUuid } = await getDashboardData(projectUuid);

  return (
    <ProjectPageShell
      fillHeight
      title={
        <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-2">
          <h1 className="min-w-0 truncate">{t("nav.overview")}</h1>
          <ProjectCwdSummary projectUuid={projectUuid} />
        </div>
      }
      description={
        project.description?.trim() ? (
          <CollapsibleMarkdown
            content={project.description}
            className="leading-relaxed"
          />
        ) : (
          t("ideaTracker.overviewSubtitle")
        )
      }
    >
        {/* IdeaTracker reads useSearchParams() (via usePanelUrl) so the idea
            side-panel selection tracks the URL on soft navigation. Next 15
            requires a Suspense boundary above any useSearchParams() consumer,
            else the whole route opts into client-side rendering (+ build
            warning). The fallback fills the same flex cell so the static header
            above streams with no layout jump. */}
        <Suspense
          fallback={
            <div className="flex h-full flex-col gap-3" aria-hidden>
              <div className="flex h-9 items-center justify-between gap-3">
                <div className="h-9 w-56 animate-pulse rounded-lg bg-secondary" />
                <div className="h-9 w-28 animate-pulse rounded-lg bg-secondary" />
              </div>
              <div className="min-h-[12rem] flex-1 animate-pulse rounded-lg bg-secondary/70" />
            </div>
          }
        >
          <IdeaTracker
            projectUuid={projectUuid}
            projectName={project.name}
            currentUserUuid={currentUserUuid}
            initialTrackerData={trackerData}
            initialStatsData={{ stats, recentActivities: activities }}
            initialSelectedIdeaUuid={initialSelectedIdeaUuid}
          />
        </Suspense>
    </ProjectPageShell>
  );
}
