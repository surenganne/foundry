// src/app/(dashboard)/projects/[uuid]/documents/page.tsx
// Server Component - UUID obtained from URL

import Link from "next/link";
import { getTranslations } from "next-intl/server";
import { Button } from "@/components/ui/button";
import { FilePlus } from "lucide-react";
import { apiCall } from "@/lib/api-client";
import type { ListDocumentsResult } from "@/types/api";
import { requireProjectPageAccess } from "../access-guard";
import { CreateDocumentDialog } from "./create-document-dialog";
import { AnimatedEmptyState } from "@/components/animated-empty-state";
import { DocumentGrid } from "./document-grid";
import { docTypeConfig } from "./doc-type-config";
import { ProjectPageShell, ProjectSectionLink } from "@/components/project-page-shell";

interface PageProps {
  params: Promise<{ uuid: string }>;
  searchParams: Promise<{ type?: string }>;
}

export default async function DocumentsPage({ params, searchParams }: PageProps) {
  const { uuid: projectUuid } = await params;
  const { type: filter = "all" } = await searchParams;
  const t = await getTranslations();

  // Access gate: unauthenticated → /login, no project access → 404
  await requireProjectPageAccess(projectUuid);

  // Get all Documents
  const res = await apiCall<ListDocumentsResult["documents"]>(
    `/projects/${projectUuid}/documents/overview`
  );
  if (!res.ok) {
    return (
      <ProjectPageShell title={<h1>{t("documents.title")}</h1>}>
        <div role="alert" className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-destructive/40 bg-destructive/12 px-4 py-3 text-sm text-destructive">
          <p>{t("documents.loadError")}</p>
          <Button asChild variant="outline" size="sm">
            <Link href={`/projects/${projectUuid}/documents`}>{t("documents.retry")}</Link>
          </Button>
        </div>
      </ProjectPageShell>
    );
  }
  const allDocuments = res.data;

  // Calculate count per type
  const typeCounts = allDocuments.reduce((acc, doc) => {
    acc[doc.type] = (acc[doc.type] || 0) + 1;
    return acc;
  }, {} as Record<string, number>);

  // Filter by selected type
  const filteredDocuments = filter === "all"
    ? allDocuments
    : allDocuments.filter((doc) => doc.type === filter);

  return (
    <ProjectPageShell
      title={<h1>{t("documents.title")}</h1>}
      description={t("documents.subtitle")}
      actions={<CreateDocumentDialog projectUuid={projectUuid} />}
    >
      <nav aria-label={t("documents.title")} className="mb-3 flex gap-1 overflow-x-auto">
        <ProjectSectionLink
          href={`/projects/${projectUuid}/documents`}
          active={filter === "all"}
          className="px-2.5 py-1"
        >
          {t("documents.all")} ({allDocuments.length})
        </ProjectSectionLink>
        {Object.entries(docTypeConfig).map(([type, config]) => {
          const count = typeCounts[type] || 0;
          if (count === 0) return null;
          return (
            <ProjectSectionLink
              key={type}
              href={`/projects/${projectUuid}/documents?type=${type}`}
              active={filter === type}
              className="px-2.5 py-1"
            >
              {t(config.labelKey)} ({count})
            </ProjectSectionLink>
          );
        })}
      </nav>

      {filteredDocuments.length === 0 ? (
        <AnimatedEmptyState>
          <div className="flex flex-wrap items-center gap-x-4 gap-y-2 rounded-lg border border-dashed border-border bg-card px-4 py-4">
            <FilePlus className="h-5 w-5 shrink-0 text-muted-foreground" aria-hidden />
            <div className="min-w-0 flex-1">
              <h2 className="text-sm font-medium text-foreground">{t("documents.noDocuments")}</h2>
              <p className="text-sm text-muted-foreground">{t("documents.noDocumentsDesc")}</p>
            </div>
            <CreateDocumentDialog projectUuid={projectUuid} />
          </div>
        </AnimatedEmptyState>
      ) : (
        <DocumentGrid documents={filteredDocuments} projectUuid={projectUuid} />
      )}
    </ProjectPageShell>
  );
}