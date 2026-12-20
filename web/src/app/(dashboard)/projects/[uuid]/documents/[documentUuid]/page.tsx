// src/app/(dashboard)/projects/[uuid]/documents/[documentUuid]/page.tsx
// Server Component - UUID obtained from URL

import Link from "next/link";
import { getTranslations } from "next-intl/server";
import { Card } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { FileText, ChevronLeft } from "lucide-react";
import { FormattedDateTime } from "@/components/formatted-date-time";
import { apiCall } from "@/lib/api-client";
import type { GetDocumentResult } from "@/types/api";
import { requireProjectPageAccess, requireEntityInProject } from "../../access-guard";
import { DocumentActions } from "./document-actions";
import { DocumentContent } from "./document-content";
import { DocumentComments } from "./document-comments";
import { docTypeConfig } from "../doc-type-config";
import { ProjectPageShell } from "@/components/project-page-shell";

interface PageProps {
  params: Promise<{ uuid: string; documentUuid: string }>;
}

export default async function DocumentDetailPage({ params }: PageProps) {
  const { uuid: projectUuid, documentUuid } = await params;
  const t = await getTranslations();

  // Access gate: unauthenticated → /login, no project access → 404
  const { auth, accessLevel } = await requireProjectPageAccess(projectUuid);
  const canEdit = accessLevel !== "viewer";
  // The document must belong to this project and be visible to the caller
  await requireEntityInProject(auth, "document", documentUuid, projectUuid);

  // Get Document details
  const res = await apiCall<NonNullable<GetDocumentResult>>(`/documents/${documentUuid}`);
  if (!res.ok && res.status !== 404) {
    return (
      <ProjectPageShell title={<h1>{t("documents.title")}</h1>}>
        <div role="alert" className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-destructive/40 bg-destructive/12 px-4 py-3 text-sm text-destructive">
          <p>{t("documents.loadError")}</p>
          <Link
            href={`/projects/${projectUuid}/documents/${documentUuid}`}
            className="rounded-lg border border-border bg-card px-3 py-1.5 text-foreground transition-colors hover:bg-secondary focus-visible:ring-2 focus-visible:ring-ring"
          >
            {t("documents.retry")}
          </Link>
        </div>
      </ProjectPageShell>
    );
  }
  const document = res.ok ? res.data : null;
  if (!document) {
    return (
      <ProjectPageShell title={<h1>{t("documents.documentNotFound")}</h1>}>
        <Link href={`/projects/${projectUuid}/documents`} className="text-sm text-primary hover:underline">
          {t("documents.backToDocuments")}
        </Link>
      </ProjectPageShell>
    );
  }

  const typeConf = docTypeConfig[document.type];
  const TypeIcon = typeConf?.icon || FileText;
  const typeLabel = t(typeConf?.labelKey || "documents.typeOther");

  return (
    <ProjectPageShell
      title={
        <span className="flex min-w-0 items-center gap-2">
          <Link
            href={`/projects/${projectUuid}/documents`}
            aria-label={t("documents.backToDocuments")}
            className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring"
          >
            <ChevronLeft className="h-4 w-4" aria-hidden />
          </Link>
          <TypeIcon className="h-5 w-5 shrink-0 text-muted-foreground" aria-hidden />
          <h1 className="truncate">{document.title}</h1>
        </span>
      }
      description={
        <>
          v{document.version} {t("common.updated")} <FormattedDateTime date={document.updatedAt} />
        </>
      }
      actions={
        <>
          <Badge className={typeConf?.color || ""}>{typeLabel}</Badge>
          <DocumentActions
            documentUuid={documentUuid}
            projectUuid={projectUuid}
            documentTitle={document.title}
            canDelete={canEdit && (auth.type === "user" || auth.type === "super_admin")}
            exportDoc={{
              title: document.title,
              content: document.content ?? "",
              type: document.type,
              version: document.version,
              createdAt: document.createdAt,
              updatedAt: document.updatedAt,
              createdByName: document.createdBy?.name ?? "",
              projectName: document.project?.name ?? "",
            }}
          />
        </>
      }
    >
      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_22rem] xl:grid-cols-[minmax(0,1fr)_28rem]">
        {/* Main: prose measure is capped inside DocumentContent */}
        <DocumentContent
          documentUuid={documentUuid}
          projectUuid={projectUuid}
          initialContent={document.content || ""}
        />

        {/* Side column: details, then discussion */}
        <div className="min-w-0 space-y-4">
          <Card className="border-border p-4">
            <h2 className="mb-3 text-sm font-medium text-foreground">{t("common.details")}</h2>
            <dl className="space-y-2 text-sm">
              <div className="flex justify-between gap-3">
                <dt className="text-muted-foreground">{t("common.type")}</dt>
                <dd className="font-medium text-foreground">{typeLabel}</dd>
              </div>
              <div className="flex justify-between gap-3">
                <dt className="text-muted-foreground">{t("common.version")}</dt>
                <dd className="font-medium tabular-nums text-foreground">
                  v{document.version}
                  {document.version > 1 ? (
                    <span className="ml-2 text-xs font-normal text-muted-foreground">
                      {document.version - 1} {t("documents.previousVersions")}
                    </span>
                  ) : null}
                </dd>
              </div>
              {document.createdBy?.name ? (
                <div className="flex justify-between gap-3">
                  <dt className="text-muted-foreground">{t("documents.colAuthor")}</dt>
                  <dd className="truncate font-medium text-foreground">{document.createdBy.name}</dd>
                </div>
              ) : null}
              <div className="flex justify-between gap-3">
                <dt className="text-muted-foreground">{t("common.created")}</dt>
                <dd className="font-medium tabular-nums text-foreground">
                  <FormattedDateTime date={document.createdAt} />
                </dd>
              </div>
              <div className="flex justify-between gap-3">
                <dt className="text-muted-foreground">{t("common.updated")}</dt>
                <dd className="font-medium tabular-nums text-foreground">
                  <FormattedDateTime date={document.updatedAt} />
                </dd>
              </div>
            </dl>
            {document.proposalUuid && (
              <div className="mt-3 border-t border-border pt-3">
                <p className="mb-1 text-xs text-muted-foreground">{t("documents.sourceProposal")}</p>
                <Link
                  href={`/projects/${projectUuid}/proposals/${document.proposalUuid}`}
                  className="flex items-center gap-2 text-sm text-primary hover:underline"
                >
                  <FileText className="h-4 w-4" aria-hidden />
                  {t("documents.viewProposal")}
                </Link>
              </div>
            )}
          </Card>

          <Card className="border-border p-4">
            <h2 className="mb-3 text-sm font-medium text-foreground">{t("comments.title")}</h2>
            <DocumentComments documentUuid={documentUuid} currentUserUuid={auth.actorUuid} />
          </Card>
        </div>
      </div>
    </ProjectPageShell>
  );
}
