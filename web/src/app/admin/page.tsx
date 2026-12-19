"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { Building2, Users, Bot, Plus } from "lucide-react";
import { clientLogger } from "@/lib/logger-client";

interface Stats {
  totalCompanies: number;
  totalUsers: number;
  totalAgents: number;
}

export default function AdminDashboardPage() {
  const t = useTranslations();
  const [stats, setStats] = useState<Stats | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    fetchStats();
  }, []);

  const fetchStats = async () => {
    try {
      const response = await fetch("/api/admin/companies?pageSize=1");
      const data = await response.json();

      if (data.success) {
        setStats({
          totalCompanies: data.meta?.total || 0,
          totalUsers: 0,
          totalAgents: 0,
        });
      }
    } catch (error) {
      clientLogger.error("Failed to fetch stats:", error);
    } finally {
      setLoading(false);
    }
  };

  const statItems = [
    { label: t("admin.totalCompanies"), hint: t("admin.registeredOrgs"), value: stats?.totalCompanies, icon: Building2 },
    { label: t("admin.totalUsers"), hint: t("admin.humanUsers"), value: stats?.totalUsers, icon: Users },
    { label: t("admin.totalAgents"), hint: t("admin.aiAgents"), value: stats?.totalAgents, icon: Bot },
  ];
  const actions = [
    { href: "/admin/companies/new", title: t("admin.addCompany"), desc: t("admin.addCompanyDesc"), icon: Plus },
    { href: "/admin/companies", title: t("admin.manageCompanies"), desc: t("admin.manageCompaniesDesc"), icon: Building2 },
  ];

  return (
    <div className="mx-auto min-h-full w-full max-w-6xl bg-background px-8 py-8">
      <div className="mb-6">
        <h1 className="text-2xl font-semibold tracking-tight text-foreground">{t("admin.dashboard")}</h1>
        <p className="mt-1 text-sm text-muted-foreground">{t("admin.welcome")}</p>
      </div>

      <dl className="mb-8 grid divide-y divide-border rounded-lg border border-border bg-card md:grid-cols-3 md:divide-x md:divide-y-0">
        {statItems.map(({ label, hint, value, icon: Icon }) => (
          <div key={label} className="p-4">
            <dt className="flex items-center justify-between text-sm font-medium text-muted-foreground">
              {label}
              <Icon className="h-4 w-4" aria-hidden />
            </dt>
            <dd className="mt-1 text-2xl font-semibold tabular-nums text-foreground">
              {loading ? "…" : value || 0}
            </dd>
            <p className="mt-0.5 text-xs text-muted-foreground">{hint}</p>
          </div>
        ))}
      </dl>

      <section aria-labelledby="admin-quick-actions">
        <h2 id="admin-quick-actions" className="text-sm font-semibold text-foreground">{t("admin.quickActions")}</h2>
        <p className="mb-3 text-sm text-muted-foreground">{t("admin.commonTasks")}</p>
        <ul className="divide-y divide-border rounded-lg border border-border bg-card">
          {actions.map(({ href, title, desc, icon: Icon }) => (
            <li key={href}>
              <Link
                href={href}
                className="flex items-center gap-3 px-4 py-3 outline-none transition-colors hover:bg-secondary/60 focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
              >
                <span className="flex h-8 w-8 items-center justify-center rounded-md bg-secondary text-muted-foreground">
                  <Icon className="h-4 w-4" aria-hidden />
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block text-sm font-medium text-foreground">{title}</span>
                  <span className="block text-xs text-muted-foreground">{desc}</span>
                </span>
              </Link>
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}
