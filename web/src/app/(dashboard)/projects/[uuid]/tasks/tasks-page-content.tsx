// src/app/(dashboard)/projects/[uuid]/tasks/tasks-page-content.tsx
// Server Component — shared by both /tasks and /tasks/[taskUuid] pages

import Link from "next/link";
import { getTranslations } from "next-intl/server";
import { Button } from "@/components/ui/button";
import { apiCall } from "@/lib/api-client";
import type { ListTasksResult } from "@/types/api";
import { requireProjectPageAccess, requireEntityInProject } from "../access-guard";
import { TaskViewToggle } from "./task-view-toggle";
import { ProjectPageShell } from "@/components/project-page-shell";

interface TasksPageContentProps {
  projectUuid: string;
  initialSelectedTaskUuid?: string;
}

export async function TasksPageContent({
  projectUuid,
  initialSelectedTaskUuid,
}: TasksPageContentProps) {
  const t = await getTranslations();

  // Access gate: unauthenticated → /login, no project access → 404
  const { auth } = await requireProjectPageAccess(projectUuid);
  // A deep-linked task must belong to this project and be visible to the caller
  if (initialSelectedTaskUuid) {
    await requireEntityInProject(auth, "task", initialSelectedTaskUuid, projectUuid);
  }

  // Get all Tasks
  const res = await apiCall<ListTasksResult["tasks"]>(`/projects/${projectUuid}/tasks/overview`);
  if (!res.ok) {
    return (
      <div className="flex min-h-[40vh] flex-col items-center justify-center gap-4 p-8 text-center">
        <h1 className="text-xl font-semibold text-foreground">{t("tasks.title")}</h1>
        <p className="max-w-md text-sm text-muted-foreground">
          {t("tasks.loadError")}
        </p>
        <Button asChild variant="outline">
          <Link href={`/projects/${projectUuid}/tasks`}>{t("tasks.retry")}</Link>
        </Button>
      </div>
    );
  }
  const tasks = res.data;

  const totalHours = tasks.reduce((sum, task) => sum + (task.storyPoints || 0), 0);

  return (
    <ProjectPageShell
      fillHeight
      title={<h1>{t("tasks.title")}</h1>}
      description={
        <>
          {t("tasks.subtitle")}
          {totalHours > 0 && (
            <span className="ml-2 tabular-nums text-foreground">
              {totalHours.toFixed(1)} {t("tasks.agentHours")}
            </span>
          )}
        </>
      }
    >
      <TaskViewToggle
        projectUuid={projectUuid}
        initialTasks={tasks}
        currentUserUuid={auth.actorUuid}
        initialSelectedTaskUuid={initialSelectedTaskUuid}
      />
    </ProjectPageShell>
  );
}
