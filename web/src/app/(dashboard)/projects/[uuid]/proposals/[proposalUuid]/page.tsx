// src/app/(dashboard)/projects/[uuid]/proposals/[proposalUuid]/page.tsx
// Server Component - UUID obtained from URL
// Container Model: Proposal contains documentDrafts and taskDrafts

import Link from "next/link";
import { getTranslations } from "next-intl/server";
import {
  ArrowLeft,
  Pencil,
  AlertCircle,
  Bot,
  User,
  Link as LinkIcon,
} from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ProjectPageShell } from "@/components/project-page-shell";
import { AgentAvatar } from "@/components/ui/agent-avatar";
import { UserIdentityAvatar as UserAvatar } from "@/components/user-identity-avatar";
import { Separator } from "@/components/ui/separator";
import { MarkdownContent } from "@/components/markdown-content";
import { FormattedDateTime } from "@/components/formatted-date-time";
import { apiCall } from "@/lib/api-client";
import type { DocumentDraft, GetIdeaResult, GetMaterializedEntitiesResult, GetProposalResult, ReferenceArtifactResponse, TaskDraft } from "@/types/api";
import { requireProjectPageAccess, requireEntityInProject } from "../../access-guard";
import { ProposalActions } from "./proposal-actions";
import { ProposalEditor } from "./proposal-editor";
import { SourceIdeasCard } from "./source-ideas-card";
import { ProposalValidationChecklist } from "./proposal-validation-checklist";
import { DiscussionDrawer } from "./discussion-drawer";
import { ReferencesSection } from "@/components/references-section";
import { TONE_BADGE, TONE_BORDER, toneForProposal } from "@/lib/status-tone";
import { normalizeNewlines } from "../../dashboard/panels/utils";

// Status to i18n key mapping
const statusI18nKeys: Record<string, string> = {
  draft: "draft",
  pending: "pending",
  approved: "approved",
  rejected: "rejected",
  revised: "revised",
  closed: "closed",
};

// Input type to i18n key mapping
const inputTypeI18nKeys: Record<string, { key: string }> = {
  idea: { key: "ideas.title" },
  document: { key: "documents.title" },
};

interface PageProps {
  params: Promise<{ uuid: string; proposalUuid: string }>;
}

export default async function ProposalDetailPage({ params }: PageProps) {
  const { uuid: projectUuid, proposalUuid } = await params;
  const t = await getTranslations();

  // Access gate: unauthenticated → /login, no project access → 404
  const { auth, accessLevel } = await requireProjectPageAccess(projectUuid);
  const canEdit = accessLevel !== "viewer";
  // The proposal must belong to this project and be visible to the caller
  await requireEntityInProject(auth, "proposal", proposalUuid, projectUuid);

  // Get Proposal details
  const proposalRes = await apiCall<NonNullable<GetProposalResult>>(`/proposals/${proposalUuid}`);
  if (!proposalRes.ok && proposalRes.status !== 404) {
    return (
      <ProjectPageShell title={<h1>{t("proposals.pageTitle")}</h1>}>
        <div role="alert" className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-destructive/40 bg-destructive/12 px-4 py-3 text-sm text-destructive">
          <p>{t("proposals.loadError")}</p>
          <Button asChild variant="outline" size="sm">
            <Link href={`/projects/${projectUuid}/proposals/${proposalUuid}`}>{t("proposals.retry")}</Link>
          </Button>
        </div>
      </ProjectPageShell>
    );
  }
  const proposal = proposalRes.ok ? proposalRes.data : null;
  if (!proposal) {
    return (
      <ProjectPageShell title={<h1>{t("proposals.proposalNotFound")}</h1>}>
        <Link href={`/projects/${projectUuid}/proposals`} className="text-sm text-primary hover:underline">
          {t("proposals.backToProposals")}
        </Link>
      </ProjectPageShell>
    );
  }

  const documentDrafts = proposal.documentDrafts as DocumentDraft[] | null;
  const taskDrafts = proposal.taskDrafts as TaskDraft[] | null;

  // Fetch source ideas (when inputType is "idea" and inputUuids exist). Inputs
  // may live in other projects hidden from the caller (e.g. a project made
  // private after the proposal was created) — those are omitted.
  // (The API answers 404 for a hidden idea, so filtering is the same as dropping failed lookups.)
  type SourceIdea = NonNullable<GetIdeaResult>;
  const sourceIdeas: SourceIdea[] =
    proposal.inputType === "idea" && proposal.inputUuids?.length
      ? (
          await Promise.all(
            proposal.inputUuids.map(async (uuid: string) => {
              const r = await apiCall<SourceIdea>(`/ideas/${uuid}`);
              return r.ok ? r.data : null;
            })
          )
        ).filter((idea): idea is SourceIdea => idea !== null)
      : [];

  // Fetch materialized entities for revoke dialog (approved only)
  const materializedRes =
    proposal.status === "approved"
      ? await apiCall<GetMaterializedEntitiesResult>(`/proposals/${proposalUuid}/materialized`)
      : null;
  const materializedEntities = materializedRes?.ok ? materializedRes.data : null;

  // Fetch comment count for the discussion drawer badge
  const commentsRes = await apiCall<unknown[]>("/comments", {
    query: { targetType: "proposal", targetUuid: proposalUuid, pageSize: 1 },
  });
  const commentCount = commentsRes.ok ? Number(commentsRes.meta?.total ?? 0) : 0;

  // Fetch linked reference artifacts (external evidence) for the sidebar card.
  const referencesRes = await apiCall<{ references: ReferenceArtifactResponse[] }>("/references", {
    query: { targetType: "proposal", targetUuid: proposalUuid },
  });
  const references = referencesRes.ok ? referencesRes.data.references : [];

  return (
    <ProjectPageShell
      title={
        <span className="flex min-w-0 items-center gap-2">
          <Link
            href={`/projects/${projectUuid}/proposals`}
            aria-label={t("nav.proposals")}
            className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring"
          >
            <ArrowLeft className="h-4 w-4" aria-hidden />
          </Link>
          <h1 className="truncate">{proposal.title}</h1>
          <Badge className={`shrink-0 border-0 text-[11px] font-semibold ${TONE_BADGE[toneForProposal(proposal.status)]}`}>
            {t(`status.${statusI18nKeys[proposal.status] || proposal.status}`)}
          </Badge>
        </span>
      }
      description={
        <span className="inline-flex items-center gap-2">
          <FormattedDateTime date={proposal.createdAt} />
          {proposal.createdBy && (
            <span className="inline-flex items-center gap-1">
              {proposal.createdByType === "agent" ? (
                <AgentAvatar name={proposal.createdBy.name} size={16} className="rounded-full" />
              ) : (
                <UserAvatar userUuid={proposal.createdBy.uuid} name={proposal.createdBy.name} avatarSeed={proposal.createdBy.avatarSeed} size={16} decorative />
              )}
              {proposal.createdBy.name}
            </span>
          )}
        </span>
      }
      actions={
        <>
          <DiscussionDrawer
            proposalUuid={proposalUuid}
            currentUserUuid={auth.actorUuid}
            commentCount={commentCount}
          />
          {canEdit && (
            <ProposalActions
              proposalUuid={proposalUuid}
              projectUuid={projectUuid}
              status={proposal.status}
              materializedEntities={materializedEntities}
            />
          )}
        </>
      }
    >
      {/* Status notice: one compact row above both columns */}
      {proposal.status === "draft" && (
        <div className="mb-4 flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg border border-border bg-secondary px-3 py-2 text-sm">
          <span className="flex items-center gap-2 font-medium text-foreground">
            <Pencil className="h-3.5 w-3.5" aria-hidden />
            {t("proposals.draftStatus")}
          </span>
          <span className="text-muted-foreground">{t("proposals.draftNotice")}</span>
        </div>
      )}
      {proposal.status === "pending" && (
        <div className={`mb-4 flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg border bg-warning/12 px-3 py-2 text-sm ${TONE_BORDER.warning}`}>
          <span className="flex items-center gap-2 font-medium text-warning">
            <AlertCircle className="h-3.5 w-3.5" aria-hidden />
            {t("proposals.awaitingReview")}
          </span>
          <span className="text-muted-foreground">{t("proposals.reviewInstructions")}</span>
        </div>
      )}
      {proposal.status === "closed" && (
        <div className="mb-4 rounded-lg border border-border bg-secondary px-3 py-2 text-sm">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <span className="flex items-center gap-2 font-medium text-foreground">
              <AlertCircle className="h-3.5 w-3.5" aria-hidden />
              {t("proposals.closedNotice")}
            </span>
            {proposal.review?.reviewNote && (
              <span className="text-muted-foreground">
                {t("proposals.rejectionReason")}: {proposal.review.reviewNote}
                {proposal.review.reviewedBy && <> ({proposal.review.reviewedBy.name}{proposal.review.reviewedAt && <>, <FormattedDateTime date={proposal.review.reviewedAt} /></>})</>}
              </span>
            )}
          </div>
        </div>
      )}

      {/* Content: main + side column using the full width */}
      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_22rem] xl:grid-cols-[minmax(0,1fr)_26rem]">
        {/* Main Content */}
        <div className="min-w-0 space-y-4">
          {/* Description */}
          {proposal.description && (
            <Card className="border-border shadow-none rounded-lg gap-0 py-0">
              <CardHeader className="border-b border-secondary px-4 py-3">
                <CardTitle className="text-[13px] font-semibold text-foreground">
                  {t("common.description")}
                </CardTitle>
              </CardHeader>
              <CardContent className="px-4 py-3">
                <div className="prose prose-sm max-w-[75ch] text-muted-foreground">
                  <MarkdownContent>{normalizeNewlines(proposal.description)}</MarkdownContent>
                </div>
              </CardContent>
            </Card>
          )}

          {/* Validation Checklist (draft only) */}
          {proposal.status === "draft" && (
            <ProposalValidationChecklist
              key={`checklist-${documentDrafts?.length ?? 0}-${taskDrafts?.length ?? 0}`}
              projectUuid={projectUuid}
              proposalUuid={proposalUuid}
              status={proposal.status}
            />
          )}

          {/* Editable Document and Task Drafts */}
          <ProposalEditor
            proposalUuid={proposalUuid}
            projectUuid={projectUuid}
            status={proposal.status}
            documentDrafts={documentDrafts}
            taskDrafts={taskDrafts}
          />
        </div>

        {/* Sidebar */}
        <div className="min-w-0 space-y-4">
          {/* Details Card */}
          <Card className="border-border shadow-none rounded-lg gap-0 py-0 overflow-hidden">
            <CardHeader className="border-b border-secondary px-4 py-3">
              <CardTitle className="text-[13px] font-semibold text-foreground">
                {t("common.details")}
              </CardTitle>
            </CardHeader>
            <CardContent className="space-y-3 px-4 py-3">
              <div className="flex items-center justify-between">
                <span className="text-xs text-muted-foreground">{t("proposals.inputType")}</span>
                <span className="text-xs font-medium text-foreground">
                  {t(inputTypeI18nKeys[proposal.inputType]?.key || "common.unknown")}
                </span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-xs text-muted-foreground">{t("proposals.creatorType")}</span>
                <span className="flex items-center gap-1.5 text-xs font-medium text-foreground">
                  {proposal.createdByType === "agent" ? (
                    <><Bot className="h-3 w-3 text-primary" />{t("common.agent")}</>
                  ) : (
                    <><User className="h-3 w-3 text-muted-foreground" />{t("common.user")}</>
                  )}
                </span>
              </div>
              <Separator className="bg-secondary" />
              <div className="flex items-center justify-between">
                <span className="text-xs text-muted-foreground">{t("common.created")}</span>
                <span className="text-xs font-medium text-muted-foreground">
                  <FormattedDateTime date={proposal.createdAt} />
                </span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-xs text-muted-foreground">{t("common.updated")}</span>
                <span className="text-xs font-medium text-muted-foreground">
                  <FormattedDateTime date={proposal.updatedAt} />
                </span>
              </div>
            </CardContent>
          </Card>

          {/* Source Ideas Card */}
          {sourceIdeas.length > 0 && (
            <SourceIdeasCard
              ideas={sourceIdeas.map((idea) => ({
                uuid: idea!.uuid,
                title: idea!.title,
                content: idea!.content,
                status: idea!.status,
                assignee: idea!.assignee,
                createdAt: idea!.createdAt,
              }))}
              projectUuid={projectUuid}
              currentUserUuid={auth.actorUuid}
            />
          )}

          {/* References Card — external evidence linked to this proposal */}
          <Card className="border-border shadow-none rounded-lg gap-0 py-0 overflow-hidden">
            <CardHeader className="border-b border-secondary px-4 py-3">
              <div className="flex items-center gap-2">
                <LinkIcon className="h-4 w-4 text-primary" />
                <CardTitle className="text-[13px] font-semibold text-foreground">
                  {t("references.title")}
                </CardTitle>
              </div>
            </CardHeader>
            <CardContent className="px-4 py-3">
              <ReferencesSection
                targetType="proposal"
                targetUuid={proposal.uuid}
                canWrite
                initialReferences={references}
              />
            </CardContent>
          </Card>

          {/* Review Info */}
          {proposal.review && (
            <Card className="border-border shadow-none rounded-lg gap-0 py-0 overflow-hidden">
              <CardHeader className="border-b border-secondary px-4 py-3">
                <CardTitle className="text-[13px] font-semibold text-foreground">
                  {t("proposals.reviewInfo")}
                </CardTitle>
              </CardHeader>
              <CardContent className="space-y-3 px-4 py-3">
                <div className="flex items-center justify-between">
                  <span className="text-xs text-muted-foreground">{t("proposals.reviewedBy")}</span>
                  <span className="text-xs font-medium text-muted-foreground">
                    {proposal.review.reviewedBy?.name || "-"}
                  </span>
                </div>
                {proposal.review.reviewedAt && (
                  <div className="flex items-center justify-between">
                    <span className="text-xs text-muted-foreground">{t("proposals.reviewedAt")}</span>
                    <span className="text-xs font-medium text-muted-foreground">
                      <FormattedDateTime date={proposal.review.reviewedAt} />
                    </span>
                  </div>
                )}
                {proposal.review.reviewNote && (
                  <>
                    <Separator className="bg-secondary" />
                    <div>
                      <span className="text-[11px] text-muted-foreground">{t("proposals.reviewNote")}</span>
                      <div className={`mt-1.5 rounded-lg px-3 py-2 text-xs font-medium ${TONE_BADGE[proposal.status === "approved" || proposal.status === "rejected" ? toneForProposal(proposal.status) : "neutral"]}`}>
                        {proposal.review.reviewNote}
                      </div>
                    </div>
                  </>
                )}
              </CardContent>
            </Card>
          )}

          {/* Rejection / Review Note (shown on draft after reject) */}
          {proposal.status === "draft" && proposal.review?.reviewNote && (
            <Card className="border-destructive/40 bg-destructive/10 shadow-none rounded-lg gap-0 py-0">
              <CardContent className="p-4">
                <div className="flex items-start gap-2.5">
                  <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-destructive" />
                  <div>
                    <h3 className="text-xs font-semibold text-destructive">{t("proposals.rejectionReason")}</h3>
                    <p className="mt-1 text-xs text-muted-foreground">{proposal.review.reviewNote}</p>
                    {proposal.review.reviewedBy && (
                      <p className="mt-2 text-[11px] text-muted-foreground">
                        {proposal.review.reviewedBy.name}
                        {proposal.review.reviewedAt && <>, <FormattedDateTime date={proposal.review.reviewedAt} /></>}
                      </p>
                    )}
                  </div>
                </div>
              </CardContent>
            </Card>
          )}

        </div>
      </div>
    </ProjectPageShell>
  );
}
