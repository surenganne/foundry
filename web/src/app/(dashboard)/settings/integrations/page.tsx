"use client";

import { Suspense } from "react";
import { useTranslations } from "next-intl";
import { ConnectionsPanel } from "@/components/integrations/connections-panel";

export default function IntegrationsSettingsPage() {
  const t = useTranslations("integrations");
  return (
    <div className="mx-auto w-full max-w-3xl p-4 sm:p-6">
      <h1 className="text-xl font-semibold text-foreground">{t("page.title")}</h1>
      <p className="mb-6 mt-1 text-[13px] text-muted-foreground">{t("page.subtitle")}</p>
      <Suspense fallback={null}>
        <ConnectionsPanel />
      </Suspense>
    </div>
  );
}
