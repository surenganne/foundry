"use client";

import { useState, useEffect, useCallback } from "react";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { Card } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { UserIdentityAvatar as UserAvatar } from "@/components/user-identity-avatar";
import { AgentAvatar } from "@/components/ui/agent-avatar";
import { MarkdownContent } from "@/components/markdown-content";
import type { DocumentDraft, TaskDraft } from "@/types/api";
import { useRealtimeEntityTypeEvent } from "@/contexts/realtime-context";
import { useIsMobile } from "@/hooks/use-mobile";
import { PresenceIndicator } from "@/components/ui/presence-indicator";
import { motion } from "framer-motion";
import { fetchProposalsAction } from "./actions";
import { useCanEditProject } from "@/contexts/project-access-context";

interface Proposal {
  uuid: string;
  title: string;
  description: string | null;
  inputType: string;
  documentDrafts: DocumentDraft[] | null;
  taskDrafts: TaskDraft[] | null;
  status: string;
  createdBy: { type: string; uuid: string; name: string; avatarSeed?: string | null } | null;
  createdByType: string;
  review: {
    reviewedBy: { type: string; uuid: string; name: string };
    reviewNote: string | null;
    reviewedAt: string | null;
  } | null;
  createdAt: string;
}

interface ProposalKanbanProps {
  projectUuid: string;
  proposals: Proposal[];
}

// Column config — matches task kanban pattern
const columnConfigs = [
  { id: "draft", labelKey: "status.draft", statuses: ["draft"] },
  { id: "pending", labelKey: "status.pendingReview", statuses: ["pending"] },
  {
    id: "completed",
    labelKey: "proposals.completed",
    statuses: ["approved", "closed"],
  },
];

// Status badge colors — same palette as task kanban
const statusColors: Record<string, string> = {
  draft: "bg-secondary  text-muted-foreground",
  pending: "bg-warning/12  text-warning ",
  approved: "bg-success/12  text-success ",
  closed: "bg-secondary  text-muted-foreground",
};

const statusI18nKeys: Record<string, string> = {
  draft: "draft",
  pending: "pendingReview",
  approved: "approved",
  closed: "closed",
};

function getTypeTagKey(proposal: Proposal): string | null {
  const docCount = proposal.documentDrafts?.length || 0;
  const taskCount = proposal.taskDrafts?.length || 0;

  if (docCount > 0 && taskCount > 0) return "proposals.typeDocumentAndTasks";
  if (docCount > 0)
    return docCount === 1
      ? "proposals.typeNewDocument"
      : "proposals.typeDocumentUpdate";
  if (taskCount > 0) return "proposals.typeTaskBreakdown";
  return null;
}

// Mobile filter tabs — "all" plus one per column
const mobileFilterTabs = [
  { id: "all", labelKey: "proposals.all", statuses: [] as string[] },
  ...columnConfigs,
];

function ProposalCard({
  proposal,
  projectUuid,
  t,
}: {
  proposal: Proposal;
  projectUuid: string;
  t: ReturnType<typeof useTranslations>;
}) {
  const typeTagKey = getTypeTagKey(proposal);

  return (
    <Link
      href={`/projects/${projectUuid}/proposals/${proposal.uuid}`}
      className="block"
    >
      <PresenceIndicator entityType="proposal" entityUuid={proposal.uuid}>
      <Card className="cursor-pointer border-border bg-card p-3 transition-colors hover:border-primary">
        {/* Row 1: Status badge + Type tag */}
        <div className="mb-1.5 flex items-start justify-between">
          <Badge
            className={
              statusColors[proposal.status] || statusColors.draft
            }
          >
            {t(
              `status.${statusI18nKeys[proposal.status] || proposal.status}`
            )}
          </Badge>
          {typeTagKey && (
            <span className="rounded bg-warning/12  px-2 py-0.5 text-xs font-medium text-warning ">
              {t(typeTagKey)}
            </span>
          )}
        </div>

        {/* Title */}
        <h4 className="mb-1 text-sm font-medium leading-snug text-foreground">
          {proposal.title}
        </h4>

        {/* Description */}
        {proposal.description && (
          <div className="prose prose-sm max-w-none mb-1.5 line-clamp-1 text-xs text-muted-foreground">
            <MarkdownContent>{proposal.description}</MarkdownContent>
          </div>
        )}

        {/* Bottom row: Creator */}
        <div className="flex items-center justify-between text-xs text-muted-foreground">
          {proposal.createdBy && (
            <span className="flex items-center gap-1">
              {proposal.createdByType === "agent" ? (
                <AgentAvatar name={proposal.createdBy.name} size={16} className="rounded-full" />
              ) : (
                <UserAvatar userUuid={proposal.createdBy.uuid} name={proposal.createdBy.name} avatarSeed={proposal.createdBy.avatarSeed} size={16} decorative />
              )}
              {proposal.createdBy.name}
            </span>
          )}
        </div>
      </Card>
      </PresenceIndicator>
    </Link>
  );
}

export function ProposalKanban({ projectUuid, proposals: initialProposals }: ProposalKanbanProps) {
    const canEdit = useCanEditProject();
  const t = useTranslations();
  const isMobile = useIsMobile();
  const [activeFilter, setActiveFilter] = useState("all");
  const [proposals, setProposals] = useState(initialProposals);

  // Sync from server component on navigation
  useEffect(() => { setProposals(initialProposals); }, [initialProposals]);

  // Refetch proposals locally on SSE — no router.refresh()
  const refetchProposals = useCallback(async () => {
    const result = await fetchProposalsAction(projectUuid);
    if (result.success) {
      setProposals(result.data);
    }
  }, [projectUuid]);

  useRealtimeEntityTypeEvent("proposal", refetchProposals);

  const getProposalsForColumn = (statuses: string[]) =>
    proposals.filter((p) => statuses.includes(p.status));

  // Mobile: vertical list with horizontal status filter tabs
  if (isMobile) {
    const activeTab = mobileFilterTabs.find((tab) => tab.id === activeFilter) || mobileFilterTabs[0];
    const filteredProposals =
      activeFilter === "all"
        ? proposals
        : getProposalsForColumn(activeTab.statuses);

    return (
      <div className="flex flex-1 flex-col">
        {/* Horizontal status filter tabs */}
        <div className="flex gap-2 overflow-x-auto pb-3 mb-4">
          {mobileFilterTabs.map((tab) => {
            const count =
              tab.id === "all"
                ? proposals.length
                : getProposalsForColumn(tab.statuses).length;
            const isActive = activeFilter === tab.id;

            return (
              <button
                key={tab.id}
                onClick={() => setActiveFilter(tab.id)}
                className={`flex shrink-0 items-center gap-1.5 rounded-full px-3 py-1.5 text-sm font-medium transition-colors ${
                  isActive
                    ? "bg-primary text-primary-foreground"
                    : "bg-secondary text-muted-foreground hover:bg-accent "
                }`}
              >
                {t(tab.labelKey)}
                <span
                  className={`rounded-full px-1.5 py-0.5 text-xs ${
                    isActive
                      ? "bg-card/20 text-primary-foreground"
                      : "bg-card text-muted-foreground"
                  }`}
                >
                  {count}
                </span>
              </button>
            );
          })}
        </div>

        {/* Vertical proposal list */}
        <div className="flex-1 space-y-3">
          {filteredProposals.length === 0 ? (
            <motion.div
              initial={{ opacity: 0, scale: 0.98 }}
              animate={{ opacity: 1, scale: 1 }}
              transition={{ duration: 0.2, ease: [0, 0, 0.2, 1] }}
              className="flex h-28 flex-col items-center justify-center gap-2 rounded-lg border-2 border-dashed border-border px-4 text-center text-sm text-muted-foreground"
            >
              <span>{t("proposals.noProposals")}</span>
              {canEdit ? (
                <Link href={`/projects/${projectUuid}/proposals/new`} className="text-xs font-medium text-primary hover:underline">
                  {t("proposals.createProposal")}
                </Link>
              ) : null}
            </motion.div>
          ) : (
            filteredProposals.map((proposal) => (
              <ProposalCard
                key={proposal.uuid}
                proposal={proposal}
                projectUuid={projectUuid}
                t={t}
              />
            ))
          )}
        </div>
      </div>
    );
  }

  // Desktop: horizontal kanban columns
  return (
    <div className="flex min-h-0 flex-1 gap-3 overflow-x-auto">
      {columnConfigs.map((column) => {
        const columnProposals = getProposalsForColumn(column.statuses);

        return (
          <div
            key={column.id}
            className="flex min-h-0 min-w-[260px] flex-1 basis-0 flex-col rounded-lg bg-secondary p-2"
          >
            {/* Column Header — same as task kanban */}
            <div className="mb-1 flex items-center justify-between px-1">
              <div className="flex items-center gap-2">
                <h3 className="text-sm font-medium text-foreground">
                  {t(column.labelKey)}
                </h3>
                <span className="rounded-full bg-card px-2 py-0.5 text-xs font-medium tabular-nums text-muted-foreground">
                  {columnProposals.length}
                </span>
              </div>
            </div>

            {/* Cards */}
            {/* pt-3: leave room for PresenceIndicator badge above first card */}
            <div className="min-h-0 flex-1 space-y-2 overflow-y-auto pt-2">
              {columnProposals.length === 0 ? (
                <motion.div
                  initial={{ opacity: 0, scale: 0.98 }}
                  animate={{ opacity: 1, scale: 1 }}
                  transition={{ duration: 0.2, ease: [0, 0, 0.2, 1] }}
                  className="flex h-28 flex-col items-center justify-center gap-2 rounded-lg border-2 border-dashed border-border px-3 text-center text-sm text-muted-foreground"
                >
                  <span>{t("proposals.noProposals")}</span>
                  {canEdit ? (
                    <Link href={`/projects/${projectUuid}/proposals/new`} className="text-xs font-medium text-primary hover:underline">
                      {t("proposals.createProposal")}
                    </Link>
                  ) : null}
                </motion.div>
              ) : (
                columnProposals.map((proposal) => (
                  <ProposalCard
                    key={proposal.uuid}
                    proposal={proposal}
                    projectUuid={projectUuid}
                    t={t}
                  />
                ))
              )}
            </div>
          </div>
        );
      })}
    </div>
  );
}
