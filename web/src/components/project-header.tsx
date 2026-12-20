"use client";

// Persistent one-row project bar (identity + section tabs), rendered once by projects/[uuid]/layout.tsx.

import { usePathname } from "next/navigation";
import { useTranslations } from "next-intl";
import { ProjectLockIndicator } from "@/components/project-lock-indicator";
import { ProjectSectionLink } from "@/components/project-page-shell";

const SECTIONS = [
  { seg: "dashboard", key: "nav.overview" },
  { seg: "tasks", key: "nav.tasks" },
  { seg: "proposals", key: "nav.proposals" },
  { seg: "documents", key: "nav.documents" },
  { seg: "graph", key: "nav.graph" },
  { seg: "activity", key: "nav.activity" },
  { seg: "settings", key: "nav.settings" },
] as const;

export function ProjectHeader({
  projectUuid,
  name,
  visibility,
}: {
  projectUuid: string;
  name: string;
  visibility?: string | null;
}) {
  const t = useTranslations();
  const pathname = usePathname() ?? "";
  const base = `/projects/${projectUuid}`;

  return (
    <div className="sticky top-0 z-20 shrink-0 border-b border-border bg-background">
      <div className="flex h-12 w-full items-center gap-4 px-4 md:px-6 lg:px-8">
        <div className="flex min-w-0 max-w-[40%] shrink-0 items-center gap-2 sm:max-w-[16rem]">
          <span className="truncate text-sm font-semibold text-foreground" title={name}>
            {name}
          </span>
          <ProjectLockIndicator visibility={visibility} showLabel />
        </div>
        <nav
          aria-label={t("projectNav.ariaLabel")}
          className="flex min-w-0 flex-1 items-center gap-0.5 overflow-x-auto"
        >
          {SECTIONS.map(({ seg, key }) => {
            const href = `${base}/${seg}`;
            const active = pathname === href || pathname.startsWith(`${href}/`);
            return (
              <ProjectSectionLink key={seg} href={href} active={active}>
                {t(key)}
              </ProjectSectionLink>
            );
          })}
        </nav>
      </div>
    </div>
  );
}
