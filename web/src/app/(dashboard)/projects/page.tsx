"use client";

import React, { useCallback, useEffect, useState } from "react";
import { useTranslations } from "next-intl";
import Link from "next/link";
import { useRealtimeEntityTypeEvent } from "@/contexts/realtime-context";
import {
  DragDropContext,
  Droppable,
  Draggable,
  type DropResult,
} from "@hello-pangea/dnd";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Card } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import { Search,
  Plus,
  ChevronDown,
  ChevronRight,
  ArrowRight,
  List,
  Grid2X2,
  SquareCheckBig,
  Lightbulb,
  FileText,
  Copy,
  Check as CheckIcon,
  Bot,
  Layers,
  Pin,
} from "lucide-react";
import { Progress } from "@/components/ui/progress";
import { MoveProjectConfirmDialog } from "@/components/move-project-confirm-dialog";
import { CreateProjectGroupDialog } from "@/components/create-project-group-dialog";
import { CreateProjectDialog } from "@/components/create-project-dialog";
import { getProjectInitials, getProjectIconColor, projectIconStyle } from "@/lib/project-colors";
import { useProjectQuickAccess } from "@/contexts/project-quick-access-context";
import { ProjectLockIndicator } from "@/components/project-lock-indicator";
import { ProjectsHome } from "@/components/projects-home";
import { TONE_BADGE, TONE_TEXT, toneColor, type StatusTone } from "@/lib/status-tone";
import { hasStoredExpandedGroups, readExpandedGroups, writeExpandedGroups } from "./group-expansion-preference";

type SurfaceMode = "home" | "organize";

// Types
interface ProjectData {
  uuid: string;
  name: string;
  description: string | null;
  groupUuid: string | null;
  visibility?: string;
  createdAt: string;
  updatedAt: string;
  counts: {
    ideas: number;
    documents: number;
    tasks: number;
    doneTasks: number;
    proposals: number;
  };
}

interface ProjectGroupData {
  uuid: string;
  name: string;
  description: string | null;
  projectCount: number;
  createdAt: string;
  updatedAt: string;
  visibility?: "public" | "private";
  canManage?: boolean;
  canCreateProject?: boolean;
}

// Progress tone by completion; bar is a theme-aware CSS color, text a tone class.
function getProgressColor(percent: number): { bar: string; text: string } {
  const tone: StatusTone = percent >= 60 ? "success" : percent >= 30 ? "warning" : "danger";
  return { bar: toneColor(tone), text: TONE_TEXT[tone] };
}

function useRelativeDate() {
  const t = useTranslations("time");
  return (dateStr: string) => {
    const now = new Date();
    const date = new Date(dateStr);
    const diffMs = now.getTime() - date.getTime();
    const diffMinutes = Math.floor(diffMs / (1000 * 60));
    const diffHours = Math.floor(diffMs / (1000 * 60 * 60));
    const diffDays = Math.floor(diffMs / (1000 * 60 * 60 * 24));
    if (diffMinutes < 1) return t("justNow");
    if (diffMinutes < 60) return t("minutesAgo", { minutes: diffMinutes });
    if (diffHours < 24) return t("hoursAgo", { hours: diffHours });
    if (diffDays === 0) return t("today");
    if (diffDays === 1) return t("yesterday");
    return t("daysAgo", { days: diffDays });
  };
}


type ViewMode = "list" | "grid";

function ProjectStats({ counts, compact = false }: { counts: ProjectData["counts"]; compact?: boolean }) {
  const t = useTranslations();
  return (
    <span className="flex items-center gap-2 text-xs text-muted-foreground">
      <span className="inline-flex items-center gap-1">
        <SquareCheckBig className={`text-muted-foreground ${compact ? "h-[11px] w-[11px]" : "h-3 w-3"}`} />
        {counts.tasks}{!compact && ` ${t("projects.tasks")}`}
      </span>
      <span className="inline-flex items-center gap-1">
        <Lightbulb className={`text-muted-foreground ${compact ? "h-[11px] w-[11px]" : "h-3 w-3"}`} />
        {counts.ideas}{!compact && ` ${t("projects.ideas")}`}
      </span>
      <span className="inline-flex items-center gap-1">
        <FileText className={`text-muted-foreground ${compact ? "h-[11px] w-[11px]" : "h-3 w-3"}`} />
        {counts.documents}{!compact && ` ${t("projects.docs")}`}
      </span>
    </span>
  );
}

// Pin/unpin toggle rendered on each project card. It consumes the SHARED
// ProjectQuickAccessProvider (mounted at the dashboard shell) — reading pin
// state via isPinned() and mutating via pin()/unpin() — so a card pin updates
// the SAME aggregate the sidebar reads and appears there immediately, no
// reload. NEVER fetch the aggregate independently here: the shared provider is
// exactly what closes the cross-surface gap (the review blocker). The card is
// wrapped in a <Link>, so the click must stop propagation + prevent default to
// toggle the pin without navigating into the project.
function ProjectPinToggle({ project }: { project: ProjectData }) {
  const t = useTranslations();
  const { isPinned, pin, unpin } = useProjectQuickAccess();
  const pinned = isPinned(project.uuid);

  const handleClick = (e: React.MouseEvent) => {
    e.preventDefault();
    e.stopPropagation();
    if (pinned) void unpin(project.uuid);
    else void pin(project.uuid);
  };

  return (
    <Button
      variant="ghost"
      size="icon"
      onClick={handleClick}
      aria-label={
        pinned
          ? t("quickAccess.unpinProject", { name: project.name })
          : t("quickAccess.pinProject", { name: project.name })
      }
      title={pinned ? t("quickAccess.unpin") : t("quickAccess.pin")}
      className={`h-6 w-6 shrink-0 hover:text-primary ${
        pinned ? "text-primary" : "text-muted-foreground"
      }`}
    >
      <Pin className={`h-3.5 w-3.5 ${pinned ? "fill-current" : ""}`} />
    </Button>
  );
}

function ProjectGridCard({ project }: { project: ProjectData }) {
  const t = useTranslations();
  const formatRelative = useRelativeDate();
  const initials = getProjectInitials(project.name);
  const iconColor = getProjectIconColor(project.name);
  const progress = project.counts.tasks > 0
    ? Math.round((project.counts.doneTasks / project.counts.tasks) * 100)
    : 0;
  const progressColor = getProgressColor(progress);
  const isEmpty = project.counts.tasks === 0;
  const isComplete = progress === 100 && !isEmpty;

  return (
    <div className="flex flex-col gap-2.5 rounded-lg border border-border bg-card p-3 transition-colors hover:bg-secondary">
      {/* Header */}
      <div className="flex items-start gap-2.5">
        <div
          className="project-icon flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-xs font-bold"
          style={projectIconStyle(iconColor)}
        >
          {initials}
        </div>
        <div className="min-w-0 flex-1">
          <span className="block truncate text-[13px] font-semibold text-foreground">
            {project.name}
          </span>
          {(project.visibility === "private" || isEmpty || isComplete) && (
            <div className="mt-1 flex flex-wrap items-center gap-1.5">
              <ProjectLockIndicator visibility={project.visibility} showLabel />
              {isEmpty && (
                <Badge variant="outline" className="shrink-0 border-border bg-secondary px-1.5 py-0 text-xs font-medium text-muted-foreground">
                  {t("projects.empty")}
                </Badge>
              )}
              {isComplete && (
                <Badge variant="outline" className="shrink-0 border-primary/20 bg-primary/10 px-1.5 py-0 text-xs font-medium text-primary">
                  {t("projects.complete")}
                </Badge>
              )}
            </div>
          )}
        </div>
        <div className="ml-auto -mr-1 shrink-0">
          <ProjectPinToggle project={project} />
        </div>
      </div>

      {/* Stats */}
      <ProjectStats counts={project.counts} />

      {/* Progress */}
      <div className="flex flex-col gap-1.5">
        <Progress
          value={progress}
          className="h-1.5 w-full bg-secondary"
          style={{ '--progress-indicator': progressColor.bar } as React.CSSProperties}
        />
        <div className="flex justify-between">
          <span className={`${progressColor.text} text-[11px] font-semibold`}>
            {progress}%
          </span>
          <span className="text-[11px] text-muted-foreground">
            {formatRelative(project.updatedAt)}
          </span>
        </div>
      </div>
    </div>
  );
}

// One shared column template so the header row and every project row align.
const LIST_COLS =
  "md:grid-cols-[minmax(0,1fr)_3.5rem_3.5rem_3.5rem_10rem_5.5rem_1.75rem]";

function ProjectListHeader() {
  const t = useTranslations();
  return (
    <div
      className={`hidden border-b border-border/70 px-4 py-1.5 text-xs text-muted-foreground md:grid ${LIST_COLS} md:gap-3`}
    >
      <span>{t("projects.nameColumn")}</span>
      <span className="text-right">{t("projects.tasks")}</span>
      <span className="text-right">{t("projects.ideas")}</span>
      <span className="text-right">{t("projects.docs")}</span>
      <span>{t("projects.taskProgress")}</span>
      <span className="text-right">{t("projects.updated")}</span>
      <span aria-hidden />
    </div>
  );
}

function ProjectListRow({ project, showDivider = true }: { project: ProjectData; showDivider?: boolean }) {
  const t = useTranslations();
  const formatRelative = useRelativeDate();
  const initials = getProjectInitials(project.name);
  const iconColor = getProjectIconColor(project.name);
  const progress = project.counts.tasks > 0
    ? Math.round((project.counts.doneTasks / project.counts.tasks) * 100)
    : 0;
  const progressColor = getProgressColor(progress);
  const isEmpty = project.counts.tasks === 0;
  const isComplete = progress === 100 && !isEmpty;
  const cell = "hidden text-right text-sm tabular-nums text-muted-foreground md:block";

  return (
    <div
      className={`flex w-full flex-col gap-1.5 px-4 py-2.5 md:grid ${LIST_COLS} md:items-center md:gap-3 md:py-1.5 ${
        showDivider ? "border-b border-border/70" : ""
      }`}
    >
      <div className="flex min-w-0 items-center gap-2.5">
        <div
          className="project-icon flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-xs font-bold"
          style={projectIconStyle(iconColor)}
        >
          {initials}
        </div>
        <div className="flex min-w-0 flex-1 items-center gap-2">
          <span className="min-w-0 truncate text-sm font-semibold text-foreground">
            {project.name}
          </span>
          {(project.visibility === "private" || isEmpty || isComplete) && (
            <div className="flex shrink-0 items-center gap-1.5">
              <ProjectLockIndicator visibility={project.visibility} showLabel />
              {isEmpty && (
                <Badge variant="outline" className={`shrink-0 border-0 px-1.5 py-0 text-xs font-medium ${TONE_BADGE.warning}`}>
                  {t("projects.empty")}
                </Badge>
              )}
              {isComplete && (
                <Badge variant="outline" className={`shrink-0 border-0 px-1.5 py-0 text-xs font-medium ${TONE_BADGE.success}`}>
                  {t("projects.complete")}
                </Badge>
              )}
            </div>
          )}
        </div>
        <div className="shrink-0 md:hidden">
          <ProjectPinToggle project={project} />
        </div>
      </div>

      <span className={cell}>{project.counts.tasks}</span>
      <span className={cell}>{project.counts.ideas}</span>
      <span className={cell}>{project.counts.documents}</span>

      <div className="hidden items-center gap-2 md:flex">
        <Progress
          value={progress}
          className="h-1.5 flex-1 bg-secondary"
          style={{ '--progress-indicator': progressColor.bar } as React.CSSProperties}
        />
        <span className={`${progressColor.text} w-9 text-right text-xs font-semibold tabular-nums`}>
          {progress}%
        </span>
      </div>
      <span className="hidden text-right text-xs text-muted-foreground md:block">
        {formatRelative(project.updatedAt)}
      </span>
      <div className="hidden md:block">
        <ProjectPinToggle project={project} />
      </div>

      {/* Mobile: compact stats, time and percentage, then the bar */}
      <div className="flex items-center justify-between md:hidden">
        <span className="flex items-center gap-3 text-xs text-muted-foreground">
          <ProjectStats counts={project.counts} compact />
          <span>{formatRelative(project.updatedAt)}</span>
        </span>
        <span className={`${progressColor.text} text-xs font-semibold`}>
          {progress}%
        </span>
      </div>
      <div className="md:hidden">
        <Progress
          value={progress}
          className="h-1 w-full bg-secondary"
          style={{ '--progress-indicator': progressColor.bar } as React.CSSProperties}
        />
      </div>
    </div>
  );
}

const UNGROUPED_DROPPABLE_ID = "__ungrouped__";

// One bay: a droppable shelf header (name, count, actions) over dense project
// rows (list) or compact tiles (grid). Shared by real groups and Ungrouped.
function Bay({
  droppableId,
  title,
  muted = false,
  lockVisibility,
  showLock = false,
  meta,
  groupHref,
  canCreate,
  onNewProject,
  open,
  onOpenChange,
  projects,
  viewMode,
  hideWhenEmpty = false,
}: {
  droppableId: string;
  title: string;
  muted?: boolean;
  lockVisibility?: "public" | "private";
  showLock?: boolean;
  meta?: React.ReactNode;
  groupHref?: string;
  canCreate: boolean;
  onNewProject: () => void;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  projects: ProjectData[];
  viewMode: ViewMode;
  hideWhenEmpty?: boolean;
}) {
  const t = useTranslations();

  return (
    <Droppable droppableId={droppableId}>
      {(provided, snapshot) => {
        if (hideWhenEmpty && projects.length === 0 && !snapshot.isDraggingOver) {
          return (
            <div ref={provided.innerRef} {...provided.droppableProps} className="hidden">
              {provided.placeholder}
            </div>
          );
        }
        return (
          <div ref={provided.innerRef} {...provided.droppableProps}>
            <Collapsible open={open} onOpenChange={onOpenChange}>
              <Card
                className={`overflow-hidden rounded-lg border-border gap-0 py-0 shadow-none transition-colors ${
                  snapshot.isDraggingOver ? "border-primary bg-primary/[0.04]" : ""
                }`}
              >
                <div className="flex items-center justify-between gap-2 border-b border-border/80 bg-secondary/40 px-3 py-1.5 md:px-4">
                  <CollapsibleTrigger className="flex min-h-8 min-w-0 flex-1 cursor-pointer items-center gap-2 rounded-md text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
                    {open ? (
                      <ChevronDown className="h-4 w-4 shrink-0 text-muted-foreground" aria-hidden />
                    ) : (
                      <ChevronRight className="h-4 w-4 shrink-0 text-muted-foreground" aria-hidden />
                    )}
                    <h2
                      className={`truncate text-sm font-semibold ${
                        muted ? "text-muted-foreground" : "text-foreground"
                      }`}
                    >
                      {title}
                    </h2>
                    {showLock && <ProjectLockIndicator kind="group" visibility={lockVisibility} />}
                    <Badge
                      variant="secondary"
                      className="shrink-0 border-0 bg-secondary text-xs font-medium tabular-nums text-muted-foreground"
                    >
                      {projects.length}
                    </Badge>
                    {meta}
                  </CollapsibleTrigger>
                  <div className="flex shrink-0 items-center gap-1">
                    {groupHref && (
                      <Button variant="ghost" size="sm" className="text-xs text-primary hover:text-primary/90" asChild>
                        <Link href={groupHref} aria-label={t("projectGroups.viewDashboard")}>
                          <span className="hidden md:inline">{t("projectGroups.viewDashboard")}</span>
                          <ArrowRight className="h-3 w-3" aria-hidden />
                        </Link>
                      </Button>
                    )}
                    {canCreate && (
                      <Button
                        variant="outline"
                        size="sm"
                        className="border-border text-xs"
                        onClick={onNewProject}
                        aria-label={t("projects.newProject")}
                      >
                        <Plus className="h-3 w-3" aria-hidden />
                        <span className="hidden md:inline">{t("projects.newProject")}</span>
                      </Button>
                    )}
                  </div>
                </div>

                <CollapsibleContent>
                  {projects.length === 0 && !snapshot.isDraggingOver ? (
                    <p className="px-4 py-3 text-sm text-muted-foreground">
                      {t("projectGroups.noProjectsInGroup")}
                    </p>
                  ) : (
                    <>
                      {viewMode === "list" && projects.length > 0 && <ProjectListHeader />}
                      <div className={viewMode === "grid" ? "grid gap-3 p-3 sm:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-4" : ""}>
                        {projects.map((project, index) => (
                          <Draggable key={project.uuid} draggableId={project.uuid} index={index}>
                            {(provided, snapshot) => (
                              <div
                                ref={provided.innerRef}
                                {...provided.draggableProps}
                                {...provided.dragHandleProps}
                              >
                                <Link
                                  href={`/projects/${project.uuid}/dashboard`}
                                  draggable={false}
                                  className="block focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset"
                                  onClick={(e) => {
                                    if (snapshot.isDragging) e.preventDefault();
                                  }}
                                >
                                  {viewMode === "grid" ? (
                                    <div className={snapshot.isDragging ? "rotate-1 opacity-90 shadow-md" : ""}>
                                      <ProjectGridCard project={project} />
                                    </div>
                                  ) : (
                                    <div
                                      className={`transition-colors hover:bg-secondary ${
                                        snapshot.isDragging ? "rotate-1 opacity-90 shadow-md rounded-lg bg-card" : ""
                                      }`}
                                    >
                                      <ProjectListRow project={project} showDivider={index < projects.length - 1} />
                                    </div>
                                  )}
                                </Link>
                              </div>
                            )}
                          </Draggable>
                        ))}
                      </div>
                    </>
                  )}
                  {provided.placeholder}
                </CollapsibleContent>
              </Card>
            </Collapsible>
          </div>
        );
      }}
    </Droppable>
  );
}

function GroupSection({
  group,
  projects,
  stats,
  onNewProject,
  open,
  onOpenChange,
  viewMode,
}: {
  group: ProjectGroupData;
  projects: ProjectData[];
  stats: { totalTasks: number; completedTasks: number; openIdeas: number };
  onNewProject: () => void;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  viewMode: ViewMode;
}) {
  const t = useTranslations();
  const completionRate =
    stats.totalTasks > 0
      ? Math.round((stats.completedTasks / stats.totalTasks) * 100)
      : 0;

  return (
    <Bay
      droppableId={group.uuid}
      title={group.name}
      showLock
      lockVisibility={group.visibility}
      meta={
        <span className="ml-1 hidden items-center gap-3 text-xs font-normal tabular-nums text-muted-foreground md:flex">
          <span>
            {stats.totalTasks} {t("projects.tasks")}
          </span>
          <span>
            {completionRate}% {t("projectGroups.complete")}
          </span>
          <span>
            {stats.openIdeas} {t("projectGroups.openIdeas")}
          </span>
        </span>
      }
      groupHref={`/project-groups/${group.uuid}`}
      canCreate={group.canCreateProject === true}
      onNewProject={onNewProject}
      open={open}
      onOpenChange={onOpenChange}
      projects={projects}
      viewMode={viewMode}
    />
  );
}

function UngroupedSection({ projects, onNewProject, viewMode, open, onOpenChange }: { projects: ProjectData[]; onNewProject: () => void; viewMode: ViewMode; open: boolean; onOpenChange: (open: boolean) => void }) {
  const t = useTranslations();
  return (
    <Bay
      droppableId={UNGROUPED_DROPPABLE_ID}
      title={t("projectGroups.ungrouped")}
      muted
      canCreate
      onNewProject={onNewProject}
      open={open}
      onOpenChange={onOpenChange}
      projects={projects}
      viewMode={viewMode}
      hideWhenEmpty
    />
  );
}

interface PendingMove {
  projectUuid: string;
  projectName: string;
  sourceGroupName: string;
  targetGroupUuid: string | null;
  targetGroupName: string;
}

export default function ProjectsPage() {
  const t = useTranslations();
  const [projects, setProjects] = useState<ProjectData[]>([]);
  const [groups, setGroups] = useState<ProjectGroupData[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadFailed, setLoadFailed] = useState(false);
  const [pendingMove, setPendingMove] = useState<PendingMove | null>(null);
  const [projectQuery, setProjectQuery] = useState("");
  const [viewMode, setViewMode] = useState<ViewMode>(() => {
    if (typeof window !== "undefined") {
      const saved = localStorage.getItem("foundry_projects_view_mode");
      if (saved === "list" || saved === "grid") return saved;
    }
    return "list";
  });
  useEffect(() => {
    localStorage.setItem("foundry_projects_view_mode", viewMode);
  }, [viewMode]);

  const [surfaceMode, setSurfaceMode] = useState<SurfaceMode>(() => {
    if (typeof window !== "undefined") {
      const saved = localStorage.getItem("foundry_projects_surface_mode");
      if (saved === "home" || saved === "organize") return saved;
    }
    return "organize";
  });
  useEffect(() => {
    localStorage.setItem("foundry_projects_surface_mode", surfaceMode);
  }, [surfaceMode]);

  // Which group cards are expanded, remembered across visits. Seed empty (so
  // server and first client render agree) and hydrate from localStorage after
  // mount — no flash, since the group cards only render once fetchData resolves.
  // A key absent from the set is collapsed, so first visits / new groups start
  // collapsed (elaboration Q2). Real groups key on group.uuid; the Ungrouped
  // section keys on UNGROUPED_DROPPABLE_ID.
  // Exception: until the user first toggles a group, every group is open so a
  // first visit shows the projects instead of a column of closed headers.
  const [expandedGroups, setExpandedGroups] = useState<Set<string>>(new Set());
  const [openByDefault, setOpenByDefault] = useState(false);
  useEffect(() => {
    setExpandedGroups(readExpandedGroups());
    setOpenByDefault(!hasStoredExpandedGroups());
  }, []);
  const toggleGroup = useCallback((key: string, open: boolean) => {
    setExpandedGroups((prev) => {
      const next = new Set(prev);
      if (openByDefault) {
        next.add(UNGROUPED_DROPPABLE_ID);
        for (const g of groups) next.add(g.uuid);
      }
      if (open) next.add(key);
      else next.delete(key);
      // Persist inside the callback (not a blanket effect) so the transient
      // empty seed never overwrites real saved state.
      writeExpandedGroups(next);
      return next;
    });
    setOpenByDefault(false);
  }, [openByDefault, groups]);

  const [showCreateGroup, setShowCreateGroup] = useState(false);
  const [createProjectTarget, setCreateProjectTarget] = useState<{ groupUuid: string | null; groupName: string } | null>(null);
  const [hasAdminAgent, setHasAdminAgent] = useState(false);
  const [promptCopied, setPromptCopied] = useState(false);

  const fetchData = useCallback(async () => {
    try {
      const [projectsRes, groupsRes] = await Promise.all([
        fetch("/api/projects?pageSize=200"),
        fetch("/api/project-groups"),
      ]);
      const projectsJson = await projectsRes.json();
      const groupsJson = await groupsRes.json();
      if (projectsJson.success) {
        setProjects(projectsJson.data.data || projectsJson.data || []);
      }
      if (groupsJson.success) {
        setGroups(groupsJson.data.groups || []);
      }
      setLoadFailed(!projectsJson.success || !groupsJson.success);
    } catch {
      setLoadFailed(true);
    } finally {
      setLoading(false);
    }
  }, []);

  // Fetch admin agent status once on mount. The empty-state tip prompts
  // the user to ask an agent to "create a project group + initial project",
  // so the right gate is project:write — match by effective permissions
  // rather than by legacy roles[] preset name, so custom-configured agents
  // also count.
  useEffect(() => {
    fetchData();
    fetch("/api/agents?pageSize=100")
      .then((res) => res.json())
      .then((json) => {
        if (json.success) {
          const agents = json.data.data || json.data || [];
          setHasAdminAgent(
            agents.some((a: { effectivePermissions?: string[] }) =>
              (a.effectivePermissions ?? []).includes("project:write"),
            ),
          );
        }
      })
      .catch(() => {});
  }, [fetchData]);

  // Auto-refresh when projects or project groups change via SSE
  useRealtimeEntityTypeEvent(["project", "project_group"], () => {
    fetchData();
  });

  // Group projects by groupUuid
  const normalizedQuery = projectQuery.trim().toLowerCase();
  const visibleProjects = normalizedQuery
    ? projects.filter((project) => project.name.toLowerCase().includes(normalizedQuery))
    : projects;

    const projectsByGroup = new Map<string, ProjectData[]>();
  const ungroupedProjects: ProjectData[] = [];

  for (const project of visibleProjects) {
    if (project.groupUuid) {
      const existing = projectsByGroup.get(project.groupUuid) || [];
      existing.push(project);
      projectsByGroup.set(project.groupUuid, existing);
    } else {
      ungroupedProjects.push(project);
    }
  }

  // Compute stats for each group
  function getGroupStats(groupProjects: ProjectData[]) {
    let totalTasks = 0;
    let completedTasks = 0;
    let openIdeas = 0;
    for (const p of groupProjects) {
      totalTasks += p.counts.tasks;
      completedTasks += p.counts.doneTasks;
      openIdeas += p.counts.ideas;
    }
    return { totalTasks, completedTasks, openIdeas };
  }

  function getGroupName(groupUuid: string | null): string {
    if (!groupUuid) return t("projectGroups.ungrouped");
    const group = groups.find((g) => g.uuid === groupUuid);
    return group?.name ?? t("projectGroups.ungrouped");
  }

  function handleDragEnd(result: DropResult) {
    const { destination, source, draggableId } = result;

    // Dropped outside a droppable
    if (!destination) return;

    // Dropped in the same group
    if (destination.droppableId === source.droppableId) return;

    // Find the project that was dragged
    const project = projects.find((p) => p.uuid === draggableId);
    if (!project) return;

    const targetGroupUuid =
      destination.droppableId === UNGROUPED_DROPPABLE_ID
        ? null
        : destination.droppableId;
    const sourceGroupUuid = project.groupUuid;

    setPendingMove({
      projectUuid: project.uuid,
      projectName: project.name,
      sourceGroupName: getGroupName(sourceGroupUuid),
      targetGroupUuid,
      targetGroupName: getGroupName(targetGroupUuid),
    });
  }

  async function handleConfirmMove(confirmationToken: string) {
    if (!pendingMove) return;
    const res = await fetch(`/api/projects/${pendingMove.projectUuid}/group`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ groupUuid: pendingMove.targetGroupUuid, confirmationToken }),
    });
    const json = await res.json();
    if (!json.success) {
      throw new Error(t("projectGroups.moveFailed"));
    }
    // Refresh data
    await fetchData();
  }

  if (loading) {
    return (
      <div
        className="mx-auto w-full max-w-[1680px] px-4 py-4 md:px-6 lg:px-8"
        aria-busy="true"
      >
        <p role="status" className="sr-only">
          {t("projects.loadingProjects")}
        </p>
        <div className="mb-4 h-8 w-48 animate-pulse rounded-md bg-secondary" aria-hidden />
        <div className="space-y-3" aria-hidden>
          {[0, 1, 2].map((i) => (
            <div key={i} className="h-32 animate-pulse rounded-lg bg-secondary" />
          ))}
        </div>
      </div>
    );
  }

  const organize = surfaceMode === "organize" && !(projects.length === 0 && groups.length === 0);
  const segment = (active: boolean) =>
    `h-8 px-2.5 text-xs ${active ? "bg-secondary font-medium text-foreground" : "text-muted-foreground"}`;

  return (
    <>
      <DragDropContext onDragEnd={handleDragEnd}>
        <div className="mx-auto w-full max-w-[1680px] bg-background px-4 py-4 md:px-6 lg:px-8">
          {/* One header row: title, search, view toggle, mode, New group */}
          <div className="mb-4 flex flex-wrap items-center gap-x-4 gap-y-2">
            <div className="flex min-w-0 items-baseline gap-3">
              <h1 className="text-xl font-semibold tracking-tight text-foreground">
                {t("projects.title")}
              </h1>
              <p className="hidden truncate text-sm text-muted-foreground 2xl:block">
                {surfaceMode === "home"
                  ? t("projects.subtitle")
                  : t("projects.organizeSubtitle")}
              </p>
            </div>
            <div className="ml-auto flex flex-wrap items-center gap-2">
              {organize && (
                <>
                  <div className="relative w-full min-w-[12rem] sm:w-64 xl:w-80">
                    <Search
                      className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground"
                      aria-hidden
                    />
                    <Input
                      value={projectQuery}
                      onChange={(e) => setProjectQuery(e.target.value)}
                      placeholder={t("projects.searchPlaceholder")}
                      aria-label={t("projects.searchPlaceholder")}
                      className="h-9 pl-9"
                    />
                  </div>
                  <div
                    className="hidden items-center rounded-lg border border-border bg-card p-0.5 md:inline-flex"
                    role="group"
                    aria-label={t("projects.viewMode")}
                  >
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      onClick={() => setViewMode("list")}
                      aria-pressed={viewMode === "list"}
                      className={`${segment(viewMode === "list")} gap-1.5`}
                    >
                      <List className="h-3.5 w-3.5" aria-hidden />
                      {t("projects.listView")}
                    </Button>
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      onClick={() => setViewMode("grid")}
                      aria-pressed={viewMode === "grid"}
                      className={`${segment(viewMode === "grid")} gap-1.5`}
                    >
                      <Grid2X2 className="h-3.5 w-3.5" aria-hidden />
                      {t("projects.gridView")}
                    </Button>
                  </div>
                </>
              )}
              <div
                className="inline-flex items-center rounded-lg border border-border bg-card p-0.5"
                role="group"
                aria-label={t("projects.modeLabel")}
              >
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  onClick={() => setSurfaceMode("organize")}
                  aria-pressed={surfaceMode === "organize"}
                  className={segment(surfaceMode === "organize")}
                >
                  {t("projects.modeOrganize")}
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  onClick={() => setSurfaceMode("home")}
                  aria-pressed={surfaceMode === "home"}
                  className={segment(surfaceMode === "home")}
                >
                  {t("projects.modeHome")}
                </Button>
              </div>
              <Button size="sm" variant="outline" onClick={() => setShowCreateGroup(true)}>
                <Plus className="h-4 w-4" aria-hidden />
                <span className="hidden sm:inline">{t("projectGroups.newProjectGroup")}</span>
                <span className="sr-only sm:hidden">{t("projectGroups.newProjectGroup")}</span>
              </Button>
            </div>
          </div>

          {loadFailed && projects.length === 0 && groups.length === 0 ? (
            <div
              role="alert"
              className="flex flex-wrap items-center gap-3 rounded-lg border border-destructive/30 bg-card px-4 py-3 text-sm text-destructive"
            >
              {t("projects.loadError")}
              <Button variant="outline" size="sm" onClick={() => void fetchData()}>
                {t("projects.loadRetry")}
              </Button>
            </div>
          ) : projects.length === 0 && groups.length === 0 ? (
            <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,24rem)]">
              <Card className="gap-4 border-border p-5">
                <div>
                  <h2 className="text-base font-semibold text-foreground">
                    {t("projects.onboarding.welcomeTitle")}
                  </h2>
                  <p className="mt-1 text-sm text-muted-foreground">
                    {t("projects.onboarding.welcomeDesc")}
                  </p>
                </div>
                <ol className="space-y-4">
                  <li className="flex gap-3">
                    <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-primary text-xs font-semibold text-primary-foreground">
                      1
                    </span>
                    <div className="min-w-0 flex-1">
                      <h3 className="text-sm font-semibold text-foreground">
                        {t("projects.onboarding.step1Title")}
                      </h3>
                      <p className="mt-0.5 text-sm text-muted-foreground">
                        {t("projects.onboarding.step1Desc")}
                      </p>
                      <Button className="mt-2" size="sm" onClick={() => setShowCreateGroup(true)}>
                        <Layers className="h-4 w-4" aria-hidden />
                        {t("projects.onboarding.createGroupBtn")}
                      </Button>
                    </div>
                  </li>
                  <li className="flex gap-3">
                    <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-secondary text-xs font-semibold text-muted-foreground">
                      2
                    </span>
                    <div className="min-w-0 flex-1">
                      <h3 className="text-sm font-semibold text-muted-foreground">
                        {t("projects.onboarding.step2Title")}
                      </h3>
                      <p className="mt-0.5 text-sm text-muted-foreground">
                        {t("projects.onboarding.step2Desc")}
                      </p>
                    </div>
                  </li>
                </ol>
              </Card>

              <div className="space-y-4">
                <Card className="gap-3 border-border p-5">
                  <dl className="space-y-3 text-sm">
                    <div>
                      <dt className="font-semibold text-foreground">
                        {t("projects.onboarding.whatIsGroupTitle")}
                      </dt>
                      <dd className="mt-0.5 text-muted-foreground">
                        {t("projects.onboarding.whatIsGroupDesc")}
                      </dd>
                    </div>
                    <div>
                      <dt className="font-semibold text-foreground">
                        {t("projects.onboarding.whatIsProjectTitle")}
                      </dt>
                      <dd className="mt-0.5 text-muted-foreground">
                        {t("projects.onboarding.whatIsProjectDesc")}
                      </dd>
                    </div>
                  </dl>
                </Card>

                {hasAdminAgent && (
                  <Card className="gap-2 border-border bg-secondary p-5">
                    <h3 className="flex items-center gap-2 text-sm font-semibold text-foreground">
                      <Bot className="h-4 w-4 text-primary" aria-hidden />
                      {t("projects.onboarding.agentTipTitle")}
                    </h3>
                    <p className="text-sm text-muted-foreground">
                      {t("projects.onboarding.agentTipDesc")}
                    </p>
                    <div className="relative">
                      <pre className="whitespace-pre-wrap break-words rounded-md border border-border bg-card p-3 pr-10 text-xs text-foreground">
                        {t("projects.onboarding.agentPromptDefault")}
                      </pre>
                      <Button
                        variant="ghost"
                        size="icon"
                        className="absolute right-2 top-2 h-7 w-7 text-muted-foreground hover:text-primary"
                        aria-label={t("projects.onboarding.copiedPrompt")}
                        onClick={() => {
                          navigator.clipboard.writeText(t("projects.onboarding.agentPromptDefault"));
                          setPromptCopied(true);
                          setTimeout(() => setPromptCopied(false), 2000);
                        }}
                      >
                        {promptCopied ? (
                          <CheckIcon className={`h-3.5 w-3.5 ${TONE_TEXT.success}`} />
                        ) : (
                          <Copy className="h-3.5 w-3.5" />
                        )}
                      </Button>
                    </div>
                    {promptCopied && (
                      <p role="status" className={`text-xs ${TONE_TEXT.success}`}>
                        {t("projects.onboarding.copiedPrompt")}
                      </p>
                    )}
                  </Card>
                )}
              </div>
            </div>
          ) : surfaceMode === "home" ? (
            <ProjectsHome
              projects={projects}
              onOrganize={() => setSurfaceMode("organize")}
            />
          ) : (
            <div className="space-y-3">
              {normalizedQuery && visibleProjects.length === 0 && (
                <div className="rounded-lg border border-dashed border-border bg-card px-6 py-8 text-center">
                  <p className="text-sm font-medium text-foreground">{t("projects.noSearchResults")}</p>
                  <p className="mt-1 text-sm text-muted-foreground">{t("projects.noSearchResultsHint")}</p>
                </div>
              )}
              {groups.map((group) => {
                const groupProjects = projectsByGroup.get(group.uuid) || [];
                if (normalizedQuery && groupProjects.length === 0) return null;
                const stats = getGroupStats(groupProjects);
                return (
                  <GroupSection
                    key={group.uuid}
                    group={group}
                    projects={groupProjects}
                    stats={stats}
                    open={openByDefault || expandedGroups.has(group.uuid)}
                    onOpenChange={(o) => toggleGroup(group.uuid, o)}
                    viewMode={viewMode}
                    onNewProject={() => setCreateProjectTarget({ groupUuid: group.uuid, groupName: group.name })}
                  />
                );
              })}

              {(!normalizedQuery || ungroupedProjects.length > 0) && (
                <UngroupedSection
                  projects={ungroupedProjects}
                  viewMode={viewMode}
                  open={openByDefault || expandedGroups.has(UNGROUPED_DROPPABLE_ID)}
                  onOpenChange={(o) => toggleGroup(UNGROUPED_DROPPABLE_ID, o)}
                  onNewProject={() => setCreateProjectTarget({ groupUuid: null, groupName: t("projectGroups.ungrouped") })}
                />
              )}
            </div>
          )}
        </div>
      </DragDropContext>

      {/* Move confirmation dialog */}
      <MoveProjectConfirmDialog
        projectUuid={pendingMove?.projectUuid ?? ""}
        targetGroupUuid={pendingMove?.targetGroupUuid ?? null}
        open={pendingMove !== null}
        onOpenChange={(open) => {
          if (!open) setPendingMove(null);
        }}
        projectName={pendingMove?.projectName ?? ""}
        sourceGroupName={pendingMove?.sourceGroupName ?? ""}
        targetGroupName={pendingMove?.targetGroupName ?? ""}
        onConfirm={handleConfirmMove}
      />

      {/* Create Project Group dialog */}
      <CreateProjectGroupDialog
        open={showCreateGroup}
        onOpenChange={setShowCreateGroup}
        onCreated={() => {
          setShowCreateGroup(false);
          fetchData();
        }}
      />

      {/* Create Project dialog */}
      <CreateProjectDialog
        open={createProjectTarget !== null}
        onOpenChange={(open) => {
          if (!open) setCreateProjectTarget(null);
        }}
        groupUuid={createProjectTarget?.groupUuid ?? null}
        groupName={createProjectTarget?.groupName ?? ""}
        groupVisibility={groups.find((group) => group.uuid === createProjectTarget?.groupUuid)?.visibility}
        canCreateProject={!createProjectTarget?.groupUuid || groups.find((group) => group.uuid === createProjectTarget.groupUuid)?.canCreateProject === true}
        onCreated={() => {
          fetchData();
        }}
      />
    </>
  );
}
