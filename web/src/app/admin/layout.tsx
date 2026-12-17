"use client";

import { useEffect, useState } from "react";
import { usePathname } from "next/navigation";
import { useRouter } from "@/hooks/use-progress-router";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { Button } from "@/components/ui/button";
import { SidebarPreferences } from "@/components/sidebar-preferences";
import { LayoutDashboard, Building2, Shield, LogOut } from "lucide-react";
import { clientLogger } from "@/lib/logger-client";

interface AdminUser {
  email: string;
}

export default function AdminLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  const t = useTranslations();
  const router = useRouter();
  const pathname = usePathname();
  const [user, setUser] = useState<AdminUser | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    checkSession();
  }, []);

  const checkSession = async () => {
    try {
      const response = await fetch("/api/admin/session");
      const data = await response.json();

      if (data.success) {
        setUser({ email: data.data.email });
      } else {
        router.push("/login");
      }
    } catch {
      router.push("/login");
    } finally {
      setLoading(false);
    }
  };

  const handleLogout = async () => {
    try {
      await fetch("/api/admin/session", { method: "DELETE" });
      router.push("/login");
    } catch {
      clientLogger.error("Logout failed");
    }
  };

  if (loading) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-background">
        <div className="text-muted-foreground">{t("common.loading")}</div>
      </div>
    );
  }

  if (!user) {
    return null;
  }

  const navItems = [
    {
      href: "/admin",
      label: t("admin.dashboard"),
      icon: LayoutDashboard,
    },
    {
      href: "/admin/companies",
      label: t("admin.companies"),
      icon: Building2,
    },
  ];

  return (
    <div className="flex min-h-screen bg-background">
      {/* Sidebar — Foundry Obsidian Command Rail */}
      <aside className="dark relative flex w-60 flex-col overflow-hidden border-r border-white/10 bg-[#0F1215] text-foreground">
        <div
          aria-hidden
          className="pointer-events-none absolute -left-20 -top-20 h-48 w-48 rounded-full bg-emerald-500/15 blur-3xl"
        />
        {/* Logo */}
        <div className="relative z-10 flex h-16 items-center gap-3 border-b border-white/10 px-5">
          <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-emerald-500/15 ring-1 ring-emerald-500/30">
            <Shield className="h-4 w-4 text-emerald-400" />
          </div>
          <div className="leading-tight">
            <span className="block text-sm font-semibold tracking-tight text-white">{t("admin.title")}</span>
            <span className="block font-mono text-[10px] uppercase tracking-wider text-emerald-400/85">Foundry Control</span>
          </div>
        </div>

        {/* Navigation */}
        <nav className="flex-1 space-y-1 p-4">
          {navItems.map((item) => {
            const isActive =
              pathname === item.href ||
              (item.href !== "/admin" && pathname.startsWith(item.href));
            const Icon = item.icon;
            return (
              <Link key={item.href} href={item.href}>
                <Button
                  variant={isActive ? "secondary" : "ghost"}
                  className="w-full justify-start"
                >
                  <Icon className="mr-3 h-5 w-5" />
                  {item.label}
                </Button>
              </Link>
            );
          })}
        </nav>

        {/* User & Logout */}
        <div className="border-t p-4">
          <div className="mb-2 truncate text-sm text-muted-foreground">
            {user.email}
          </div>
          {/* Appearance + language preferences (compact paired utility row) */}
          <div className="mb-1 -ml-2">
            <SidebarPreferences />
          </div>
          <Button
            variant="ghost"
            className="w-full justify-start"
            onClick={handleLogout}
          >
            <LogOut className="mr-2 h-4 w-4" />
            {t("common.signOut")}
          </Button>
        </div>
      </aside>

      {/* Main Content */}
      <main className="flex-1 overflow-auto">{children}</main>
    </div>
  );
}
