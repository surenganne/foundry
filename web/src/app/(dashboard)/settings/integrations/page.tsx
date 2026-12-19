"use client";

import { Suspense } from "react";
import { useTranslations } from "next-intl";
import { ConnectionsPanel } from "@/components/integrations/connections-panel";

export default function IntegrationsSettingsPage() {
  const t = useTranslations("integrations");
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-baseline gap-x-3">
        <h2 className="text-lg font-semibold tracking-tight text-foreground">{t("page.title")}</h2>
        <p className="text-sm text-muted-foreground">{t("page.subtitle")}</p>
      </div>
      <Suspense fallback={null}>
        <ConnectionsPanel />
      </Suspense>
    </div>
  );
}
