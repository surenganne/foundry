"use client";

import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";
import { ExternalLink as ExternalLinkIcon } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { integrationsCall, safeHttpUrl, type ExternalLink } from "@/lib/integrations";
import { useProviderName } from "./connections-panel";

// Loaded lazily in the task detail view only: there is no batch endpoint, so the kanban never calls this.
// Failures (no links, no access, feature off) render nothing.
export function TaskExternalLinks({ taskUuid }: { taskUuid: string }) {
  const t = useTranslations("integrations.taskLinks");
  const providerName = useProviderName();
  const [links, setLinks] = useState<ExternalLink[]>([]);

  useEffect(() => {
    let cancelled = false;
    setLinks([]);
    void integrationsCall<ExternalLink[]>(`/api/tasks/${taskUuid}/external-links`).then((result) => {
      if (!cancelled && result.ok && Array.isArray(result.data)) setLinks(result.data);
    });
    return () => { cancelled = true; };
  }, [taskUuid]);

  if (links.length === 0) return null;
  return (
    <ul aria-label={t("label")} className="mt-1.5 flex flex-wrap gap-1.5">
      {links.map((l) => {
        const href = safeHttpUrl(l.externalUrl);
        const provider = providerName(l.provider);
        const key = l.externalKey || l.externalId;
        const content = (
          <>
            <ExternalLinkIcon className="h-3 w-3" aria-hidden="true" />
            {provider} {key}
          </>
        );
        return (
          <li key={`${l.connectionUuid}:${l.externalId}`}>
            {href ? (
              <a href={href} target="_blank" rel="noopener noreferrer" aria-label={t("open", { key, provider })}>
                <Badge variant="outline" className="gap-1 text-[11px]">{content}</Badge>
              </a>
            ) : (
              <Badge variant="outline" className="gap-1 text-[11px]">{content}</Badge>
            )}
          </li>
        );
      })}
    </ul>
  );
}
