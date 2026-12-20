"use client";

import Link from "next/link";
import { Badge } from "@/components/ui/badge";
import { FileText } from "lucide-react";
import { useTranslations } from "next-intl";
import { PresenceIndicator } from "@/components/ui/presence-indicator";
import { ExportDropdown } from "@/components/export-dropdown";
import { formatDateTime } from "@/lib/format-date";
import { docTypeConfig } from "./doc-type-config";

interface DocumentGridProps {
  documents: Array<{
    uuid: string;
    title: string;
    type: string;
    version: number;
    updatedAt: string | Date;
    createdBy?: { name: string } | null;
  }>;
  projectUuid: string;
}

// Shared column template so header and rows align; author hides below md.
const COLS =
  "grid items-center gap-3 grid-cols-[minmax(0,1fr)_5.5rem_2.5rem_2.25rem] md:grid-cols-[minmax(0,1fr)_6rem_3rem_10rem_9.5rem_2.25rem]";

/** Dense scan rows (title, type, version, author, updated) instead of a card grid. */
export function DocumentGrid({ documents, projectUuid }: DocumentGridProps) {
  const t = useTranslations();

  return (
    <div className="overflow-hidden rounded-lg border border-border bg-card">
      <div
        className={`${COLS} sticky top-0 z-10 border-b border-border bg-secondary px-3 py-2 text-xs font-medium text-muted-foreground`}
      >
        <span>{t("documents.colTitle")}</span>
        <span>{t("documents.colType")}</span>
        <span className="text-right">{t("documents.colVersion")}</span>
        <span className="hidden md:block">{t("documents.colAuthor")}</span>
        <span className="hidden md:block">{t("documents.colUpdated")}</span>
        <span />
      </div>
      <ul className="divide-y divide-border">
        {documents.map((doc) => {
          const typeConf = docTypeConfig[doc.type];
          const Icon = typeConf?.icon || FileText;
          return (
            <li key={doc.uuid}>
              <PresenceIndicator entityType="document" entityUuid={doc.uuid} badgeInside>
                <div className={`${COLS} min-h-10 px-3 py-1.5 transition-colors hover:bg-secondary/60`}>
                  <Link
                    href={`/projects/${projectUuid}/documents/${doc.uuid}`}
                    className="flex min-w-0 items-center gap-2.5 rounded-md text-sm text-foreground outline-none hover:text-primary focus-visible:ring-2 focus-visible:ring-ring"
                  >
                    <Icon className="h-4 w-4 shrink-0 text-muted-foreground" aria-hidden />
                    <span className="truncate font-medium">{doc.title}</span>
                  </Link>
                  <Badge className={`w-fit text-[11px] ${typeConf?.color || ""}`}>
                    {t(typeConf?.labelKey || "documents.typeOther")}
                  </Badge>
                  <span className="text-right text-xs tabular-nums text-muted-foreground">v{doc.version}</span>
                  <span className="hidden truncate text-sm text-muted-foreground md:block">
                    {doc.createdBy?.name ?? ""}
                  </span>
                  <span className="hidden text-xs tabular-nums text-muted-foreground md:block">
                    {formatDateTime(doc.updatedAt)}
                  </span>
                  <div
                    className="flex justify-end"
                    onClick={(e) => e.stopPropagation()}
                    onMouseDown={(e) => e.stopPropagation()}
                  >
                    <ExportDropdown documentUuid={doc.uuid} variant="compact" />
                  </div>
                </div>
              </PresenceIndicator>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
