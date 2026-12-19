"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { useTranslations } from "next-intl";
import { toast } from "sonner";
import { authFetch } from "@/lib/auth-client";
import { TONE_BADGE, TONE_SOLID } from "@/lib/status-tone";
import { cn } from "@/lib/utils";
import { canManageDemoData, useWorkspaceUsersAccess } from "@/components/workspace-users-navigation";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";

const COUNT_KEYS = [
  "projectGroups",
  "projects",
  "ideas",
  "proposals",
  "documents",
  "tasks",
  "comments",
  "activities",
  "references",
  "notifications",
  "agents",
  "agentConnections",
  "pullRequests",
  "mentions",
] as const;

interface DemoStatus {
  enabled: boolean;
  counts: Record<string, number>;
}

function CountList({ counts, label }: { counts: Record<string, number>; label: (key: string) => string }) {
  return (
    <dl className="grid grid-cols-2 gap-x-6 gap-y-2 text-sm sm:grid-cols-3">
      {COUNT_KEYS.map((key) => (
        <div key={key} className="flex items-baseline justify-between gap-3 border-b border-border pb-1.5">
          <dt className="text-muted-foreground">{label(key)}</dt>
          <dd className="font-medium tabular-nums text-foreground">{counts[key] ?? 0}</dd>
        </div>
      ))}
    </dl>
  );
}

export default function DemoDataPage() {
  const t = useTranslations("demoData");
  const { access, retry: retryAccess } = useWorkspaceUsersAccess(canManageDemoData);
  const router = useRouter();
  const [status, setStatus] = useState<DemoStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState<"" | "enable" | "disable">("");
  const [confirmOpen, setConfirmOpen] = useState(false);
  const inFlight = useRef(false);
  const request = useRef(0);

  const load = useCallback(async () => {
    const mine = ++request.current;
    setLoading(true);
    setError("");
    try {
      const response = await authFetch("/api/demo-data", { cache: "no-store" });
      const result = await response.json();
      if (mine !== request.current) return;
      if (!response.ok || !result.success) throw new Error();
      setStatus(result.data as DemoStatus);
    } catch {
      if (mine === request.current) setError(t("loadFailed"));
    } finally {
      if (mine === request.current) setLoading(false);
    }
  }, [t]);

  useEffect(() => {
    if (access === "allowed") void load();
    return () => {
      request.current += 1;
    };
  }, [access, load]);

  async function change(next: "enable" | "disable") {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(next);
    setError("");
    try {
      const response = await authFetch("/api/demo-data", { method: next === "enable" ? "POST" : "DELETE" });
      const result = await response.json();
      if (!response.ok || !result.success) throw new Error();
      setStatus(result.data as DemoStatus);
      setConfirmOpen(false);
      router.refresh(); // re-read server-rendered data (sidebar, home) now that projects changed
      toast.success(t(next === "enable" ? "enabled" : "disabled"));
    } catch {
      setError(t("actionFailed"));
    } finally {
      inFlight.current = false;
      setBusy("");
    }
  }

  const label = (key: string) => t(`counts.${key}`);

  if (access === "loading") {
    return <Skeleton className="h-40 w-full" role="status" aria-label={t("loading")} />;
  }
  if (access === "denied" || access === "error") {
    return (
      <Card>
        <CardContent className="space-y-3 py-6">
          <h2 className="text-lg font-semibold text-foreground">{t("deniedTitle")}</h2>
          <p className="text-sm text-muted-foreground">{t("deniedDescription")}</p>
          {access === "error" ? (
            <Button variant="outline" size="sm" onClick={retryAccess}>
              {t("retry")}
            </Button>
          ) : null}
        </CardContent>
      </Card>
    );
  }

  const enabled = status?.enabled === true;
  return (
    <section aria-labelledby="demo-data-title" className="space-y-6">
      <div>
        <h2 id="demo-data-title" className="text-lg font-semibold text-foreground">
          {t("title")}
        </h2>
        <p className="mt-1 max-w-2xl text-sm text-muted-foreground">{t("description")}</p>
      </div>

      {loading && !status ? (
        <div role="status" aria-label={t("loading")} className="space-y-3">
          <Skeleton className="h-16 w-full" />
          <Skeleton className="h-40 w-full" />
        </div>
      ) : null}

      {error ? (
        <div role="alert" className="flex flex-wrap items-center gap-3 rounded-lg bg-destructive/12 px-4 py-3 text-sm text-destructive">
          <span>{error}</span>
          {!status ? (
            <Button variant="outline" size="sm" onClick={() => void load()}>
              {t("retry")}
            </Button>
          ) : null}
        </div>
      ) : null}

      {status ? (
        <>
          <Card>
            <CardContent className="flex flex-wrap items-center justify-between gap-4 py-5">
              <div className="flex items-center gap-3">
                <span className="text-sm text-muted-foreground">{t("status")}</span>
                <span
                  data-testid="demo-status"
                  className={cn(
                    "inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-medium",
                    TONE_BADGE[enabled ? "success" : "neutral"],
                  )}
                >
                  <span aria-hidden className={cn("h-1.5 w-1.5 rounded-full", TONE_SOLID[enabled ? "success" : "neutral"])} />
                  {t(enabled ? "on" : "off")}
                </span>
                <span className="hidden text-sm text-muted-foreground sm:inline">
                  {t(enabled ? "statusOnHint" : "statusOffHint")}
                </span>
              </div>
              {enabled ? (
                <Button variant="destructive" disabled={busy !== ""} onClick={() => setConfirmOpen(true)}>
                  {t("disable")}
                </Button>
              ) : (
                <Button disabled={busy !== ""} onClick={() => void change("enable")}>
                  {busy === "enable" ? t("enabling") : t("enable")}
                </Button>
              )}
            </CardContent>
          </Card>

          <Card>
            <CardContent className="space-y-4 py-5">
              <div>
                <h3 className="text-sm font-semibold text-foreground">{t("contentsTitle")}</h3>
                <p className="mt-0.5 text-xs text-muted-foreground">{t("contentsHint")}</p>
              </div>
              <CountList counts={status.counts} label={label} />
            </CardContent>
          </Card>
        </>
      ) : null}

      <Dialog open={confirmOpen} onOpenChange={(open) => (busy === "" ? setConfirmOpen(open) : undefined)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t("confirmTitle")}</DialogTitle>
            <DialogDescription>{t("confirmDescription")}</DialogDescription>
          </DialogHeader>
          {status ? <CountList counts={status.counts} label={label} /> : null}
          {error ? (
            <p role="alert" className="text-sm text-destructive">
              {error}
            </p>
          ) : null}
          <DialogFooter>
            <Button variant="outline" disabled={busy !== ""} onClick={() => setConfirmOpen(false)}>
              {t("confirmCancel")}
            </Button>
            <Button variant="destructive" disabled={busy !== ""} onClick={() => void change("disable")}>
              {busy === "disable" ? t("disabling") : t("confirmAction")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </section>
  );
}
