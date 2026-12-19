"use client";

import { useTranslations } from "next-intl";
import { useEffect, useRef, useState, type MouseEvent } from "react";
import { BarChart3, GitFork, List, Plus } from "lucide-react";
import { Button } from "@/components/ui/button";
import { usePanelUrl } from "@/hooks/use-panel-url";
import { IdeaTrackerList } from "./idea-tracker-list";
import { IdeaTrackerStats } from "./idea-tracker-stats";
import { IdeaDetailPanel } from "./panels/idea-detail-panel";
import { NewIdeaDialog } from "./new-idea-dialog";
import { useCanEditProject } from "@/contexts/project-access-context";
import {
  adaptiveDefault,
  hasLineageInGroups,
  readStoredView,
  storeView,
  type DashboardView,
} from "./dashboard-view-preference";
import type { TrackerGroupsResult } from "@/types/api";

interface IdeaTrackerProps {
  projectUuid: string;
  /** Project display name — threaded into the new-idea dialog's conversational
   *  instruction template (display sugar; optional). */
  projectName?: string;
  currentUserUuid: string;
  initialTrackerData: TrackerGroupsResult;
  initialSelectedIdeaUuid?: string | null;
  initialStatsData: {
    stats: {
      ideas: { total: number; open: number };
      tasks: { total: number; inProgress: number; todo: number; toVerify: number; done: number };
      proposals: { total: number; pending: number };
      documents: { total: number };
    };
    recentActivities: Array<{
      uuid: string;
      targetType: string;
      action: string;
      actorName: string;
      createdAt: string;
    }>;
  };
}

export function IdeaTracker({ projectUuid, projectName, currentUserUuid, initialTrackerData, initialStatsData, initialSelectedIdeaUuid }: IdeaTrackerProps) {
  const t = useTranslations("ideaTracker");
  // Viewers (read-only members) get no create affordance — server rejects writes anyway.
  const canEdit = useCanEditProject();

  // Single owner of the view selection. The initial value is the *adaptive
  // default* (lineage when the project has derivation, else the flat list) and
  // is computed identically on server and client — localStorage is deliberately
  // NOT read here. Reading it in the initializer would make the client's first
  // render diverge from the server HTML for anyone with a stored override,
  // producing a React hydration mismatch on every load. Instead the stored
  // per-project preference is applied once after mount (effect below).
  const [view, setView] = useState<DashboardView>(() =>
    adaptiveDefault(hasLineageInGroups(initialTrackerData?.groups)),
  );
  const [showNewIdeaDialog, setShowNewIdeaDialog] = useState(false);
  const newIdeaTrigger = useRef<HTMLButtonElement | null>(null);
  const headerNewIdeaTrigger = useRef<HTMLButtonElement | null>(null);
  const openNewIdea = (event: MouseEvent<HTMLButtonElement>) => {
    newIdeaTrigger.current = event.currentTarget;
    setShowNewIdeaDialog(true);
  };
  const restoreNewIdeaFocus = (event: Event) => {
    event.preventDefault();
    // The empty-state CTA may disappear when SSE adds the first Idea. In that
    // case the header's equivalent action is the logical return target.
    const trigger = newIdeaTrigger.current?.isConnected
      ? newIdeaTrigger.current
      : headerNewIdeaTrigger.current;
    trigger?.focus();
    newIdeaTrigger.current = null;
  };

  // Apply the stored per-project override after hydration. This runs only on
  // the client (post-mount), so it can safely touch localStorage without
  // affecting the server-rendered HTML. The empty dep array means it runs once;
  // a later data refresh must never yank the user to a different view.
  useEffect(() => {
    const stored = readStoredView(projectUuid);
    if (stored) setView(stored);
  }, [projectUuid]);

  // Persist the manual choice so it wins on the next visit.
  const selectView = (next: DashboardView) => {
    setView(next);
    storeView(projectUuid, next);
  };

  // Emptiness is owned here but kept in sync with the *live* tracker data. The
  // SSR snapshot seeds the first value; the child list refetches its groups on
  // realtime idea/proposal/task events and reports the current emptiness back
  // via onEmptyChange. Without this, creating the first idea from the empty-state
  // CTA would populate the list but leave the header "New Idea" button hidden
  // (the SSR prop never updates), stranding the user with no way to add another
  // idea until a full reload.
  const [isEmpty, setIsEmpty] = useState<boolean>(() =>
    initialTrackerData
      ? Object.values(initialTrackerData.groups).reduce((n, arr) => n + arr.length, 0) === 0
      : false,
  );

  const basePath = `/projects/${projectUuid}/dashboard`;
  const { selectedId: selectedIdeaUuid, openPanel, closePanel } = usePanelUrl(basePath, initialSelectedIdeaUuid);

  // One segmented control, three peer options. Primary-fill active state, unified across
  // all three (no second control, no layout jump when switching to Stats).
  const viewOptions: { id: DashboardView; label: string; icon: typeof List }[] = [
    { id: "ideas", label: t("tabs.ideas"), icon: List },
    { id: "lineage", label: t("tabs.lineage"), icon: GitFork },
    { id: "stats", label: t("tabs.stats"), icon: BarChart3 },
  ];


  return (
    <>
    <div className="flex h-full min-h-0 flex-col">
      {/* Overview work modes — full-width toolbar, not a Settings-style left rail */}
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div className="min-w-0">
          <div
            className="inline-flex items-center gap-0.5 rounded-lg border border-border bg-card p-0.5"
            role="group"
            aria-label={t("rail.ariaLabel")}
          >
            {viewOptions.map(({ id, label, icon: Icon }) => {
              const active = view === id;
              return (
                <button
                  key={id}
                  type="button"
                  onClick={() => selectView(id)}
                  aria-pressed={active}
                  className={`flex h-8 items-center gap-1.5 rounded-md px-3 text-sm transition-colors ${
                    active
                      ? "bg-secondary font-medium text-foreground"
                      : "text-muted-foreground hover:text-foreground"
                  }`}
                >
                  <Icon className="h-3.5 w-3.5" aria-hidden />
                  {label}
                </button>
              );
            })}
          </div>
        </div>
        {canEdit && view !== "stats" && !isEmpty && (
          <Button
            ref={headerNewIdeaTrigger}
            onClick={openNewIdea}
            size="sm"
            className="gap-1.5"
          >
            <Plus className="h-4 w-4" aria-hidden />
            {t("actions.newIdea")}
          </Button>
        )}
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto">
        {view === "stats" ? (
          <IdeaTrackerStats projectUuid={projectUuid} initialData={initialStatsData} />
        ) : (
          <IdeaTrackerList
            projectUuid={projectUuid}
            initialData={initialTrackerData}
            viewMode={view === "lineage" ? "tree" : "flat"}
            onIdeaClick={openPanel}
            onNewIdea={canEdit ? openNewIdea : undefined}
            onEmptyChange={setIsEmpty}
          />
        )}
      </div>
    </div>

      <NewIdeaDialog
        open={showNewIdeaDialog}
        onOpenChange={setShowNewIdeaDialog}
        onCloseAutoFocus={restoreNewIdeaFocus}
        projectUuid={projectUuid}
        projectName={projectName}
        onCreated={(uuid) => openPanel(uuid)}
      />

      {selectedIdeaUuid && (
        <IdeaDetailPanel
          ideaUuid={selectedIdeaUuid}
          projectUuid={projectUuid}
          currentUserUuid={currentUserUuid}
          onClose={closePanel}
          onNavigate={openPanel}
        />
      )}
    </>
  );
}
