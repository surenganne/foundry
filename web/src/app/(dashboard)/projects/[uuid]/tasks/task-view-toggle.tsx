"use client";

import { useState, useEffect, useMemo, useCallback } from "react";
import { useSearchParams, useRouter, usePathname } from "next/navigation";
import { useTranslations } from "next-intl";
import { LayoutGrid, GitBranch, Plus, List, Lightbulb, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Card } from "@/components/ui/card";
import { useIsMobile } from "@/hooks/use-mobile";
import { usePanelUrl } from "@/hooks/use-panel-url";
import { ProposalFilter } from "@/components/proposal-filter";
import { KanbanBoard } from "./kanban-board";
import { DagView } from "./dag-view";
import { TaskDetailPanel } from "./task-detail-panel";
import { useCanEditProject } from "@/contexts/project-access-context";
import { AgentAvatar } from "@/components/ui/agent-avatar";
import { isAgentAssignee } from "@/lib/assignee-identity";
import { motion } from "framer-motion";
import { TONE_BADGE } from "@/lib/status-tone";
import { parseTaskScopeFilter, taskMatchesScope, IDEA_UUID_PARAM } from "./task-scope-filter";
import { getTaskIdeaSourceAction } from "./[taskUuid]/source-actions";

interface Task {
  uuid: string;
  title: string;
  description: string | null;
  status: string;
  priority: string;
  storyPoints: number | null;
  proposalUuid: string | null;
  ideaUuid?: string | null;
  assignee: {
    type: string;
    uuid: string;
    name: string;
    assignedAt: string | null;
    assignedBy: { type: string; uuid: string; name: string } | null;
  } | null;
  dependsOn?: { uuid: string; title: string; status: string }[];
  acceptanceStatus?: string;
  acceptanceSummary?: { total: number; required: number; passed: number; failed: number; pending: number; requiredPassed: number; requiredFailed: number; requiredPending: number };
}

interface TaskViewToggleProps {
  projectUuid: string;
  initialTasks: Task[];
  currentUserUuid: string;
  initialSelectedTaskUuid?: string | null;
}

// Status color configuration (same as kanban-board)
const statusColors: Record<string, string> = {
  open: "bg-warning/12  text-warning ",
  assigned: "bg-info/12  text-info ",
  in_progress: "bg-success/12  text-success ",
  to_verify: "bg-review/12  text-review ",
  done: "bg-primary/12  text-primary ",
  closed: "bg-secondary  text-muted-foreground",
};

// Status to i18n key mapping
const statusI18nKeys: Record<string, string> = {
  open: "open",
  assigned: "assigned",
  in_progress: "inProgress",
  to_verify: "toVerify",
  done: "done",
  closed: "closed",
};

// Status filter tabs for list view
const statusFilters = [
  { id: "all", labelKey: "allStatuses", statuses: [] as string[] },
  { id: "todo", labelKey: "todo", statuses: ["open", "assigned"] },
  { id: "in_progress", labelKey: "inProgress", statuses: ["in_progress"] },
  { id: "to_verify", labelKey: "toVerify", statuses: ["to_verify"] },
  { id: "done", labelKey: "done", statuses: ["done", "closed"] },
];

// Priority color configuration
const priorityColors: Record<string, string> = {
  high: TONE_BADGE.danger,
  medium: TONE_BADGE.warning,
  low: TONE_BADGE.info,
};

export function TaskViewToggle({ projectUuid, initialTasks, currentUserUuid, initialSelectedTaskUuid }: TaskViewToggleProps) {
  const t = useTranslations();
  const canEdit = useCanEditProject();
  const isMobile = useIsMobile();
  const searchParams = useSearchParams();
  const [view, setView] = useState<"kanban" | "dag" | "list">("kanban");

  const basePath = `/projects/${projectUuid}/tasks`;
  const { selectedId: selectedTaskUuid, openPanel, closePanel } = usePanelUrl(basePath, initialSelectedTaskUuid);

  const router = useRouter();
  const pathname = usePathname();

  // Parse the task scope (proposalUuids and/or the idea's linked Quick Tasks)
  // from the URL for filtering
  const scopeFilter = useMemo(() => parseTaskScopeFilter(searchParams), [searchParams]);
  const scopeIdeaUuid = scopeFilter?.ideaUuid ?? null;

  // Title of the idea the scope is limited to, for the removable filter chip.
  const [scopeIdeaTitle, setScopeIdeaTitle] = useState<string | null>(null);
  useEffect(() => {
    let cancelled = false;
    setScopeIdeaTitle(null);
    if (!scopeIdeaUuid) return;
    getTaskIdeaSourceAction(scopeIdeaUuid).then((idea) => {
      if (!cancelled) setScopeIdeaTitle(idea?.title ?? null);
    });
    return () => {
      cancelled = true;
    };
  }, [scopeIdeaUuid]);

  const clearIdeaScope = useCallback(() => {
    const params = new URLSearchParams(searchParams.toString());
    params.delete(IDEA_UUID_PARAM);
    const query = params.toString();
    router.replace(`${pathname}${query ? `?${query}` : ""}`, { scroll: false });
  }, [router, pathname, searchParams]);

  // Switch to list view on mobile after hydration
  useEffect(() => {
    if (isMobile && view === "kanban") {
      setView("list");
    }
  }, [isMobile]); // eslint-disable-line react-hooks/exhaustive-deps
  const [showCreatePanel, setShowCreatePanel] = useState(false);
  const [dagRefreshKey, setDagRefreshKey] = useState(0);
  const [activeFilter, setActiveFilter] = useState("all");

  const selectedTask = useMemo(
    () => (selectedTaskUuid ? initialTasks.find(t => t.uuid === selectedTaskUuid) ?? null : null),
    [selectedTaskUuid, initialTasks]
  );

  const handleDependencyChange = useCallback(() => {
    setDagRefreshKey(prev => prev + 1);
  }, []);

  // Apply both proposal filter and status filter
  const proposalFilteredTasks = useMemo(() => {
    if (!scopeFilter) return initialTasks;
    return initialTasks.filter(task => taskMatchesScope(task, scopeFilter));
  }, [initialTasks, scopeFilter]);

  const filteredTasks = useMemo(() => {
    const filter = statusFilters.find(f => f.id === activeFilter);
    if (!filter || filter.statuses.length === 0) return proposalFilteredTasks;
    return proposalFilteredTasks.filter(task => filter.statuses.includes(task.status));
  }, [proposalFilteredTasks, activeFilter]);

  return (
    <>
      {/* One toolbar row: filters left, view switch + New Task right */}
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
      {/* Proposal Filter */}
      <div className="flex min-w-0 flex-wrap items-center gap-2">
        <ProposalFilter projectUuid={projectUuid} />
        {scopeIdeaUuid && (
          <Badge
            variant="secondary"
            className="h-7 gap-1.5 border-border bg-secondary pl-2.5 pr-1 text-xs font-normal text-foreground"
          >
            <Lightbulb className="h-3 w-3 shrink-0 text-primary" />
            <span className="max-w-[200px] truncate">
              {t("tasks.ideaFilter.label", { title: scopeIdeaTitle ?? t("tasks.ideaFilter.fallbackTitle") })}
            </span>
            <Button
              type="button"
              variant="ghost"
              size="icon"
              className="h-5 w-5 rounded-full text-muted-foreground hover:text-foreground"
              aria-label={t("tasks.ideaFilter.clear")}
              onClick={clearIdeaScope}
            >
              <X className="h-3 w-3" />
            </Button>
          </Badge>
        )}
      </div>
      {/* Toolbar: View Toggle + New Task */}
      <div className="flex items-center gap-2">
        <div
          className="flex w-fit items-center gap-0.5 rounded-lg bg-secondary p-0.5"
          role="group"
          aria-label={t("tasks.title")}
        >
          {/* List view button - shown on mobile */}
          {isMobile && (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              aria-pressed={view === "list"}
              className={`h-8 gap-1.5 rounded-md px-3 text-xs ${
                view === "list"
                  ? "bg-primary/10 font-medium text-primary"
                  : "text-muted-foreground hover:bg-secondary/80 hover:text-foreground"
              }`}
              onClick={() => setView("list")}
            >
              <List className="h-3.5 w-3.5" />
              {t("tasks.listView")}
            </Button>
          )}
          {/* Kanban button - hidden on mobile */}
          {!isMobile && (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              aria-pressed={view === "kanban"}
              className={`h-8 gap-1.5 rounded-md px-3 text-xs ${
                view === "kanban"
                  ? "bg-primary/10 font-medium text-primary"
                  : "text-muted-foreground hover:bg-secondary/80 hover:text-foreground"
              }`}
              onClick={() => setView("kanban")}
            >
              <LayoutGrid className="h-3.5 w-3.5" />
              {t("tasks.kanbanView")}
            </Button>
          )}
          <Button
            type="button"
            variant="ghost"
            size="sm"
            aria-pressed={view === "dag"}
            className={`h-8 gap-1.5 rounded-md px-3 text-xs ${
              view === "dag"
                ? "bg-primary/10 font-medium text-primary"
                : "text-muted-foreground hover:bg-secondary/80 hover:text-foreground"
            }`}
            onClick={() => setView("dag")}
          >
            <GitBranch className="h-3.5 w-3.5" />
            {t("tasks.dagView")}
          </Button>
        </div>
        {canEdit && (
          <Button
            onClick={() => {
              closePanel();
              setShowCreatePanel(true);
            }}
          >
            <Plus className="mr-2 h-4 w-4" />
            {t("tasks.newTask")}
          </Button>
        )}
      </div>
      </div>

      {/* View Content */}
      {view === "list" ? (
        <>
          {/* Status filter tabs */}
          <div className="mb-4 flex gap-1 overflow-x-auto border-b border-border pb-2">
            {statusFilters.map((filter) => {
              const count = filter.statuses.length === 0
                ? proposalFilteredTasks.length
                : proposalFilteredTasks.filter(task => filter.statuses.includes(task.status)).length;
              return (
                <Button
                  key={filter.id}
                  variant="ghost"
                  size="sm"
                  className={`h-8 shrink-0 rounded-md px-3 text-xs ${
                    activeFilter === filter.id
                      ? "bg-secondary text-foreground font-medium"
                      : "text-muted-foreground hover:text-foreground"
                  }`}
                  onClick={() => setActiveFilter(filter.id)}
                >
                  {filter.id === "all" ? t(`tasks.${filter.labelKey}`) : t(`status.${filter.labelKey}`)}
                  <span className="ml-1.5 rounded-full bg-card px-1.5 py-0.5 text-xs font-medium text-muted-foreground">
                    {count}
                  </span>
                </Button>
              );
            })}
          </div>

          {/* Task list */}
          <div className="min-h-0 flex-1 space-y-1.5 overflow-y-auto">
            {filteredTasks.length === 0 ? (
              <motion.div
                initial={{ opacity: 0, scale: 0.98 }}
                animate={{ opacity: 1, scale: 1 }}
                transition={{ duration: 0.2, ease: [0, 0, 0.2, 1] }}
                className="flex h-24 items-center justify-center rounded-lg border-2 border-dashed border-border text-sm text-muted-foreground"
              >
                {t("tasks.noTasks")}
              </motion.div>
            ) : (
              filteredTasks.map((task) => (
                <Card
                  key={task.uuid}
                  className="cursor-pointer border-border bg-card px-3 py-2.5 transition-colors hover:border-primary"
                  onClick={() => openPanel(task.uuid)}
                >
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0 flex-1">
                      <h4 className="truncate text-sm font-medium text-foreground">{task.title}</h4>
                      {task.description && (
                        <p className="line-clamp-1 text-xs text-muted-foreground">
                          {task.description}
                        </p>
                      )}
                    </div>
                    <div className="flex shrink-0 items-center gap-2">
                      {task.storyPoints != null && task.storyPoints > 0 && (
                        <span className="rounded bg-warning/12  px-2 py-0.5 text-xs font-medium text-warning ">
                          {task.storyPoints}h
                        </span>
                      )}
                      <Badge className={priorityColors[task.priority] || ""}>
                        {t(`priority.${task.priority}`)}
                      </Badge>
                      <Badge className={statusColors[task.status] || ""}>
                        {t(`status.${statusI18nKeys[task.status] || task.status}`)}
                      </Badge>
                    </div>
                  </div>
                  {task.assignee && (
                    <div className="mt-1.5 flex items-center gap-1.5 text-xs text-muted-foreground">
                      {isAgentAssignee(task.assignee) && (
                        <AgentAvatar
                          name={task.assignee.name}
                          size={16}
                          className="shrink-0 rounded-full"
                        />
                      )}
                      <span className="truncate">{task.assignee.name}</span>
                    </div>
                  )}
                </Card>
              ))
            )}
          </div>

          {/* Detail panel for list view */}
          {selectedTask && (
            <TaskDetailPanel
              task={selectedTask}
              projectUuid={projectUuid}
              currentUserUuid={currentUserUuid}
              onClose={closePanel}
              onDependencyChange={handleDependencyChange}
            />
          )}
        </>
      ) : view === "kanban" ? (
        <KanbanBoard
          projectUuid={projectUuid}
          initialTasks={proposalFilteredTasks}
          currentUserUuid={currentUserUuid}
          selectedTaskUuid={selectedTaskUuid}
          onTaskSelect={openPanel}
          onPanelClose={closePanel}
          scopeFilter={scopeFilter}
        />
      ) : (
        <div className="flex flex-1 flex-col">
          <DagView
            projectUuid={projectUuid}
            onTaskSelect={(taskUuid) => openPanel(taskUuid)}
            refreshKey={dagRefreshKey}
          />
          {selectedTask && (
            <TaskDetailPanel
              task={selectedTask}
              projectUuid={projectUuid}
              currentUserUuid={currentUserUuid}
              onClose={closePanel}
              onDependencyChange={handleDependencyChange}
            />
          )}
        </div>
      )}

      {/* Create Task Panel */}
      {showCreatePanel && !selectedTask && (
        <TaskDetailPanel
          task={null}
          projectUuid={projectUuid}
          currentUserUuid={currentUserUuid}
          onClose={() => setShowCreatePanel(false)}
          onCreated={() => setShowCreatePanel(false)}
        />
      )}
    </>
  );
}
