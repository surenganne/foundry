// src/app/(dashboard)/projects/[uuid]/proposals/new/page.tsx
// Server Component - Create New Proposal

import { getTranslations } from "next-intl/server";
import Link from "next/link";
import { redirect } from "next/navigation";
import { Button } from "@/components/ui/button";
import { ProjectPageShell } from "@/components/project-page-shell";
import { requireProjectPageAccess } from "../../access-guard";
import { apiCall } from "@/lib/api-client";
import type { ListIdeasResult } from "@/types/api";
import { CreateProposalForm } from "./create-proposal-form";

interface PageProps {
  params: Promise<{ uuid: string }>;
  searchParams: Promise<{ ideaUuid?: string }>;
}

export default async function NewProposalPage({ params, searchParams }: PageProps) {
  const { uuid: projectUuid } = await params;
  const { ideaUuid } = await searchParams;
  const t = await getTranslations();

  // Access gate: unauthenticated → /login, no project access → 404
  const { accessLevel } = await requireProjectPageAccess(projectUuid);
  // Viewers cannot create proposals (the server rejects it too) — send them back.
  if (accessLevel === "viewer") redirect(`/projects/${projectUuid}/proposals`);

  // Get user's claimed Ideas (only assignees can create Proposals)
  const res = await apiCall<ListIdeasResult["ideas"]>(
    `/projects/${projectUuid}/ideas/assigned-to-me`
  );
  if (!res.ok) {
    return (
      <ProjectPageShell title={<h1>{t("proposals.createProposal")}</h1>}>
        <div role="alert" className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-destructive/40 bg-destructive/12 px-4 py-3 text-sm text-destructive">
          <p>{t("common.genericError")}</p>
          <Button asChild variant="outline" size="sm">
            <Link href={`/projects/${projectUuid}/proposals/new`}>{t("common.retry")}</Link>
          </Button>
        </div>
      </ProjectPageShell>
    );
  }
  // All ideas with resolved elaboration are available (ideas can be reused across proposals)
  const availableIdeas = res.data;

  return (
    <ProjectPageShell title={<h1>{t("proposals.createProposal")}</h1>}>
      <CreateProposalForm
        projectUuid={projectUuid}
        availableIdeas={availableIdeas}
        preselectedIdeaUuid={ideaUuid}
      />
    </ProjectPageShell>
  );
}
