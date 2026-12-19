"use client";

import Link from "next/link";
import { usePathname, useSearchParams } from "next/navigation";
import { useTranslations } from "next-intl";
import {
  Bell,
  Bot,
  Database,
  KeyRound,
  Link2,
  UserRound,
  Users,
} from "lucide-react";
import { cn } from "@/lib/utils";
import { canManageDemoData, useWorkspaceUsersAccess } from "@/components/workspace-users-navigation";

type Section = "agents" | "account" | "notifications";

function sectionFromSearch(params: URLSearchParams | null): Section {
  const value = params?.get("section");
  if (value === "account" || value === "notifications") return value;
  return "agents";
}

function NavLink({
  href,
  active,
  icon: Icon,
  children,
}: {
  href: string;
  active: boolean;
  icon: React.ComponentType<{ className?: string; "aria-hidden"?: boolean }>;
  children: React.ReactNode;
}) {
  return (
    <Link
      href={href}
      aria-current={active ? "page" : undefined}
      className={cn(
        "flex items-center gap-2.5 rounded-lg px-3 py-2 text-sm transition-colors",
        active
          ? "bg-primary/10 font-medium text-primary"
          : "text-muted-foreground hover:bg-secondary hover:text-foreground",
      )}
    >
      <Icon className="h-4 w-4 shrink-0" aria-hidden />
      <span>{children}</span>
    </Link>
  );
}

export function SettingsNav() {
  const t = useTranslations("settings.nav");
  const usersT = useTranslations("workspaceUsers");
  const demoT = useTranslations("demoData");
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const { access: usersAccess } = useWorkspaceUsersAccess();
  const { access: demoAccess } = useWorkspaceUsersAccess(canManageDemoData);
  const onRoot = pathname === "/settings";
  const section = onRoot ? sectionFromSearch(searchParams) : null;

  return (
    <nav
      aria-label={t("ariaLabel")}
      className="flex shrink-0 flex-row gap-1 overflow-x-auto pb-1 lg:w-52 lg:flex-col lg:gap-0.5 lg:overflow-visible lg:pb-0"
    >
      <NavLink
        href="/settings?section=account"
        active={onRoot && section === "account"}
        icon={UserRound}
      >
        {t("account")}
      </NavLink>
      <NavLink
        href="/settings"
        active={onRoot && section === "agents"}
        icon={Bot}
      >
        {t("agents")}
      </NavLink>
      <NavLink
        href="/settings?section=notifications"
        active={onRoot && section === "notifications"}
        icon={Bell}
      >
        {t("notifications")}
      </NavLink>

      <div
        className="mx-2 hidden h-px bg-border lg:my-3 lg:block"
        aria-hidden
      />
      <div className="mx-1 w-px self-stretch bg-border lg:hidden" aria-hidden />

      <NavLink
        href="/settings/teams"
        active={pathname.startsWith("/settings/teams")}
        icon={Users}
      >
        {t("teams")}
      </NavLink>
      <NavLink
        href="/settings/integrations"
        active={pathname.startsWith("/settings/integrations")}
        icon={Link2}
      >
        {t("integrations")}
      </NavLink>
      {usersAccess === "allowed" ? (
        <NavLink
          href="/settings/users"
          active={
            pathname === "/settings/users" ||
            pathname.startsWith("/settings/users/")
          }
          icon={Users}
        >
          {usersT("title")}
        </NavLink>
      ) : null}
      {demoAccess === "allowed" ? (
        <NavLink
          href="/settings/demo-data"
          active={pathname.startsWith("/settings/demo-data")}
          icon={Database}
        >
          {demoT("title")}
        </NavLink>
      ) : null}

      <p className="mt-4 hidden px-3 text-[11px] leading-relaxed text-muted-foreground lg:block">
        <KeyRound className="mr-1 inline h-3 w-3 align-text-top" aria-hidden />
        {t("hint")}
      </p>
    </nav>
  );
}

export function useSettingsSection(): Section {
  const pathname = usePathname();
  const searchParams = useSearchParams();
  if (pathname !== "/settings") return "agents";
  return sectionFromSearch(searchParams);
}
