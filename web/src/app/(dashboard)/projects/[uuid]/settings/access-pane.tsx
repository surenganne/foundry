"use client";

import { useTranslations } from "next-intl";
import { Loader2 } from "lucide-react";
import { useRouter } from "@/hooks/use-progress-router";
import { ProjectAccessTab } from "../dashboard/project-access-tab";
import { useProjectSettings } from "./project-settings-context";

export function AccessPane({ projectUuid }: { projectUuid: string }) {
  const t = useTranslations("projectAccess");
  const router = useRouter();
  const { access, accessFailed, setVisibility, reloadAccess } = useProjectSettings();

  if (access) {
    return (
      <ProjectAccessTab
        projectUuid={projectUuid}
        visibility={access.visibility}
        accessLevel={access.accessLevel}
        publicAllowed={access.publicAllowed}
        onVisibilityChange={(v) => {
          setVisibility(v);
          router.refresh();
        }}
        onMembersChanged={reloadAccess}
      />
    );
  }
  if (accessFailed) return <p role="alert" className="text-sm text-destructive">{t("loadFailed")}</p>;
  return (
    <p className="flex items-center gap-2 text-sm text-muted-foreground">
      <Loader2 className="h-4 w-4 animate-spin" aria-hidden />
      {t("loading")}
    </p>
  );
}
