"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useTranslations } from "next-intl";
import { Plug, Settings2, ShieldCheck, Users } from "lucide-react";
import { cn } from "@/lib/utils";
import { PROJECT_SETTINGS_TABS, TAB_SEGMENT, type ProjectSettingsTab } from "./settings-tabs";
import { useProjectSettings } from "./project-settings-context";

const ICONS = { general: Settings2, access: ShieldCheck, team: Users, integrations: Plug } as const;

export function ProjectSettingsNav({ projectUuid }: { projectUuid: string }) {
  const t = useTranslations();
  const pathname = usePathname();
  const { requestNavigate } = useProjectSettings();
  const base = `/projects/${projectUuid}/settings`;

  const label = (tab: ProjectSettingsTab) =>
    tab === "general"
      ? t("projectAccess.tabs.general")
      : tab === "access"
        ? t("projectAccess.tabs.access")
        : tab === "team"
          ? t("projectTeam.tab")
          : t("integrations.project.title");

  return (
    <nav
      aria-label={t("projectSettings.nav.ariaLabel")}
      className="flex shrink-0 flex-row gap-1 overflow-x-auto pb-1 md:w-44 md:flex-col md:gap-0.5 md:overflow-visible md:pb-0"
    >
      {PROJECT_SETTINGS_TABS.map((tab) => {
        const href = `${base}${TAB_SEGMENT[tab]}`;
        const active = tab === "general" ? pathname === base : pathname.startsWith(href);
        const Icon = ICONS[tab];
        return (
          <Link
            key={tab}
            href={href}
            aria-current={active ? "page" : undefined}
            onClick={(e) => {
              if (active || e.metaKey || e.ctrlKey || e.shiftKey) return;
              if (!requestNavigate(href)) e.preventDefault();
            }}
            className={cn(
              "flex shrink-0 items-center gap-2 rounded-md px-2.5 py-1.5 text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring transition-colors",
              active
                ? "bg-primary/10 font-medium text-primary"
                : "text-muted-foreground hover:bg-secondary hover:text-foreground",
            )}
          >
            <Icon className="h-4 w-4 shrink-0" aria-hidden />
            <span>{label(tab)}</span>
          </Link>
        );
      })}
    </nav>
  );
}
