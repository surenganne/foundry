"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useTranslations } from "next-intl";
import { Loader2, Lock, ShieldAlert } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription,
  AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { formatDateTime } from "@/lib/format-date";
import {
  integrationsCall, KNOWN_PROVIDER_KEYS, type Connection, type ProviderInfo, type ProvidersPayload,
} from "@/lib/integrations";
import { ConnectDialog } from "./connect-dialog";

type LoadState = "loading" | "ready" | "forbidden" | "error";

const STATUS_VARIANT = { active: "secondary", error: "destructive", disconnected: "outline" } as const;

export function useProviderName() {
  const t = useTranslations("integrations");
  return (key: string, fallback?: string) =>
    (KNOWN_PROVIDER_KEYS as readonly string[]).includes(key) ? t(`providerNames.${key}`) : (fallback ?? key);
}

export function ConnectionsPanel() {
  const t = useTranslations("integrations");
  const providerName = useProviderName();
  const searchParams = useSearchParams();
  const [state, setState] = useState<LoadState>("loading");
  const [payload, setPayload] = useState<ProvidersPayload | null>(null);
  const [connections, setConnections] = useState<Connection[]>([]);
  const [connecting, setConnecting] = useState<ProviderInfo | null>(null);
  const [toDelete, setToDelete] = useState<Connection | null>(null);
  const [notice, setNotice] = useState(searchParams?.get("connected") ? t("page.oauthConnected") : "");
  const [rowError, setRowError] = useState<{ uuid: string; message: string } | null>(null);
  const [busyUuid, setBusyUuid] = useState<string | null>(null);
  const oauthFailed = searchParams?.get("error") === "oauth_failed";

  const load = useCallback(async () => {
    setState("loading");
    const providers = await integrationsCall<ProvidersPayload>("/api/integrations/providers");
    if (!providers.ok) {
      setState(providers.status === 403 ? "forbidden" : "error");
      return;
    }
    setPayload(providers.data);
    if (providers.data.enabled) {
      const list = await integrationsCall<Connection[]>("/api/integrations/connections");
      if (!list.ok) {
        setState(list.status === 403 ? "forbidden" : "error");
        return;
      }
      setConnections(list.data);
    }
    setState("ready");
  }, []);

  useEffect(() => { void load(); }, [load]);

  async function retry(connection: Connection) {
    setBusyUuid(connection.uuid);
    setRowError(null);
    const result = await integrationsCall<Connection>(`/api/integrations/connections/${connection.uuid}/retry`, { method: "POST" });
    setBusyUuid(null);
    if (result.ok) setConnections((prev) => prev.map((c) => (c.uuid === connection.uuid ? result.data : c)));
    else setRowError({ uuid: connection.uuid, message: t("connections.retryFailed") });
  }

  async function remove(connection: Connection) {
    setToDelete(null);
    setBusyUuid(connection.uuid);
    setRowError(null);
    const result = await integrationsCall<{ deleted: boolean }>(`/api/integrations/connections/${connection.uuid}`, { method: "DELETE" });
    setBusyUuid(null);
    if (result.ok) {
      setConnections((prev) => prev.filter((c) => c.uuid !== connection.uuid));
      setNotice(t("connections.deleted"));
    } else setRowError({ uuid: connection.uuid, message: t("errors.generic") });
  }

  if (state === "loading") {
    return (
      <p role="status" className="flex items-center gap-2 text-[13px] text-muted-foreground">
        <Loader2 className="h-4 w-4 animate-spin" />
        {t("common.loading")}
      </p>
    );
  }
  if (state === "forbidden") {
    return (
      <Card role="region" aria-labelledby="readonly-title">
        <CardHeader>
          <CardTitle id="readonly-title" className="flex items-center gap-2"><Lock className="h-4 w-4" />{t("readOnly.title")}</CardTitle>
          <CardDescription>{t("readOnly.description")}</CardDescription>
        </CardHeader>
        <CardContent>
          <Button variant="outline" asChild><Link href="/settings">{t("common.backToSettings")}</Link></Button>
        </CardContent>
      </Card>
    );
  }
  if (state === "error" || !payload) {
    return (
      <div role="alert" className="flex flex-col items-start gap-3">
        <p className="text-[13px] text-destructive">{t("errors.generic")}</p>
        <Button variant="outline" onClick={() => void load()}>{t("common.retry")}</Button>
      </div>
    );
  }
  if (!payload.enabled) {
    return (
      <Card role="region" aria-labelledby="disabled-title">
        <CardHeader>
          <CardTitle id="disabled-title" className="flex items-center gap-2"><ShieldAlert className="h-4 w-4" />{t("disabled.title")}</CardTitle>
          <CardDescription>{t("disabled.description")}</CardDescription>
        </CardHeader>
        <CardContent><p className="text-[13px]">{t("disabled.step")}</p></CardContent>
      </Card>
    );
  }

  return (
    <div className="flex flex-col gap-8">
      {oauthFailed && <p role="alert" className="text-[13px] text-destructive">{t("page.oauthFailed")}</p>}
      {notice && <p role="status" className="text-[13px] text-foreground">{notice}</p>}

      <section aria-labelledby="providers-heading" className="flex flex-col gap-3">
        <h2 id="providers-heading" className="text-base font-semibold">{t("providers.title")}</h2>
        <p className="text-[12px] text-muted-foreground">
          {payload.webhooksReachable ? t("providers.webhooksReachable") : t("providers.webhooksUnreachable")}
        </p>
        {payload.providers.length === 0 ? (
          <p className="text-[13px] text-muted-foreground">{t("providers.empty")}</p>
        ) : (
          <ul className="grid gap-3 sm:grid-cols-2">
            {payload.providers.map((p) => (
              <li key={p.key}>
                <Card className="h-full">
                  <CardHeader>
                    <CardTitle>{providerName(p.key, p.name)}</CardTitle>
                    <div className="flex flex-wrap gap-1.5">
                      <Badge variant="secondary">{t("providers.tokenAuth")}</Badge>
                      {p.authModes.includes("oauth") ? (
                        <Badge variant="secondary">{t("providers.oauthAuth")}</Badge>
                      ) : (
                        <span className="text-[12px] text-muted-foreground">{t("providers.oauthNotConfigured")}</span>
                      )}
                    </div>
                  </CardHeader>
                  <CardContent>
                    <Button
                      variant="outline"
                      aria-label={t("providers.connectNamed", { provider: providerName(p.key, p.name) })}
                      onClick={() => setConnecting(p)}
                    >
                      {t("providers.connect")}
                    </Button>
                  </CardContent>
                </Card>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section aria-labelledby="connections-heading" className="flex flex-col gap-3">
        <h2 id="connections-heading" className="text-base font-semibold">{t("connections.title")}</h2>
        {connections.length === 0 ? (
          <p className="text-[13px] text-muted-foreground">{t("connections.empty")}</p>
        ) : (
          <ul className="flex flex-col gap-3">
            {connections.map((c) => {
              const name = c.displayName || providerName(c.provider);
              return (
                <li key={c.uuid}>
                  <Card>
                    <CardContent className="flex flex-col gap-2">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-medium">{name}</span>
                        <span className="text-[12px] text-muted-foreground">{providerName(c.provider)}</span>
                        <Badge variant={STATUS_VARIANT[c.status] ?? "outline"}>{t(`connections.status.${c.status}`)}</Badge>
                        <div className="ml-auto flex gap-2">
                          {c.status === "error" && (
                            <Button size="sm" variant="outline" disabled={busyUuid === c.uuid} onClick={() => void retry(c)}>
                              {busyUuid === c.uuid ? t("connections.retrying") : t("connections.retry")}
                            </Button>
                          )}
                          <Button
                            size="sm"
                            variant="outline"
                            disabled={busyUuid === c.uuid}
                            aria-label={t("connections.deleteNamed", { name })}
                            onClick={() => setToDelete(c)}
                          >
                            {t("connections.delete")}
                          </Button>
                        </div>
                      </div>
                      <p className="text-[12px] text-muted-foreground">
                        {c.lastSyncAt ? t("connections.lastSync", { date: formatDateTime(c.lastSyncAt) }) : t("connections.neverSynced")}
                      </p>
                      {c.lastError && (
                        <p className="text-[12px] text-destructive">{t("connections.lastError", { message: c.lastError })}</p>
                      )}
                      {rowError?.uuid === c.uuid && <p role="alert" className="text-[12px] text-destructive">{rowError.message}</p>}
                    </CardContent>
                  </Card>
                </li>
              );
            })}
          </ul>
        )}
      </section>

      {connecting && (
        <ConnectDialog
          provider={connecting}
          providerName={providerName(connecting.key, connecting.name)}
          onClose={() => setConnecting(null)}
          onConnected={(connection) => {
            setConnections((prev) => [...prev, connection]);
            setNotice(t("connect.success", { provider: providerName(connecting.key, connecting.name) }));
            setConnecting(null);
          }}
        />
      )}

      <AlertDialog open={toDelete !== null} onOpenChange={(open) => { if (!open) setToDelete(null); }}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{t("connections.deleteTitle")}</AlertDialogTitle>
            <AlertDialogDescription>
              {t("connections.deleteDescription", { name: toDelete?.displayName || (toDelete ? providerName(toDelete.provider) : "") })}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>{t("common.cancel")}</AlertDialogCancel>
            <AlertDialogAction onClick={() => toDelete && void remove(toDelete)}>{t("connections.deleteConfirm")}</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
