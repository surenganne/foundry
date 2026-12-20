// src/app/(dashboard)/projects/[uuid]/proposals/page.tsx
// Server Component - Proposal Kanban Board

import Link from "next/link";
import { getTranslations } from "next-intl/server";
import { Plus } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { apiCall } from "@/lib/api-client";
import type { ListProposalsResult } from "@/types/api";
import { requireProjectPageAccess } from "../access-guard";
import { ProposalKanban } from "./proposal-kanban";
import { ProjectPageShell } from "@/components/project-page-shell";

interface PageProps {
  params: Promise<{ uuid: string }>;
}

export default async function ProposalsPage({ params }: PageProps) {
  const { uuid: projectUuid } = await params;
  const t = await getTranslations();

  // Access gate: unauthenticated → /login, no project access → 404
  const { accessLevel } = await requireProjectPageAccess(projectUuid);
  const canEdit = accessLevel !== "viewer";

  const res = await apiCall<ListProposalsResult["proposals"]>(
    `/projects/${projectUuid}/proposals/overview`
  );
  if (!res.ok) {
    return (
      <div className="flex min-h-[40vh] flex-col items-center justify-center gap-4 p-8 text-center">
        <h1 className="text-xl font-semibold text-foreground">{t("proposals.pageTitle")}</h1>
        <p className="max-w-md text-sm text-muted-foreground">
          {t("proposals.loadError")}
        </p>
        <Button asChild variant="outline">
          <Link href={`/projects/${projectUuid}/proposals`}>{t("proposals.retry")}</Link>
        </Button>
      </div>
    );
  }
  const proposals = res.data;

  const pendingCount = proposals.filter((p) => p.status === "pending").length;

  return (
    <ProjectPageShell
      fillHeight
      title={<h1>{t("proposals.pageTitle")}</h1>}
      description={t("proposals.subtitle")}
      actions={
        <>
          {pendingCount > 0 && (
            <Badge className="border-transparent bg-warning/12 px-2.5 py-1 text-xs font-medium tabular-nums text-warning">
              {pendingCount} {t("proposals.pendingReview")}
            </Badge>
          )}
          {canEdit && (
            <Button asChild>
              <Link href={`/projects/${projectUuid}/proposals/new`}>
                <Plus className="mr-2 h-4 w-4" aria-hidden />
                {t("proposals.createProposal")}
              </Link>
            </Button>
          )}
        </>
      }
    >
      <ProposalKanban projectUuid={projectUuid} proposals={proposals} />
    </ProjectPageShell>
  );
}
