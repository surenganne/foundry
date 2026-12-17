"use client";

import { useCallback, useEffect, useState, type FormEvent } from "react";
import { useTranslations } from "next-intl";
import { Loader2 } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription,
  AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { formatDateTime } from "@/lib/format-date";
import {
  buildStatusMapping, integrationsCall, readStatusMapping, STATUS_ROWS,
  type Connection, type Container, type ProjectLink, type ProvidersPayload, type StatusRowId, type SyncInfo, type VendorStatus,
} from "@/lib/integrations";
import { useProviderName } from "./connections-panel";

const NONE = "__none__";
const SEARCH_DEBOUNCE_MS = 300;

type Selection = Partial<Record<StatusRowId, string>>;

export function StatusMappingEditor({
  statuses, value, onChange,
}: { statuses: VendorStatus[]; value: Selection; onChange: (row: StatusRowId, statusId: string) => void }) {
  const t = useTranslations("integrations.project.form");
  return (
    <div className="flex flex-col gap-3">
      {STATUS_ROWS.map((row) => (
        <div key={row.id} className="grid items-center gap-1.5 sm:grid-cols-2">
          <Label id={`map-${row.id}`}>{t(`statuses.${row.id}`)}</Label>
          <Select value={value[row.id] ?? NONE} onValueChange={(v) => onChange(row.id, v === NONE ? "" : v)}>
            <SelectTrigger aria-labelledby={`map-${row.id}`} className="w-full">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={NONE}>{t("unmapped")}</SelectItem>
              {statuses.map((s) => <SelectItem key={s.id} value={s.id}>{s.name}</SelectItem>)}
            </SelectContent>
          </Select>
        </div>
      ))}
    </div>
  );
}

interface LinkEditorProps {
  projectUuid: string;
  connections: Connection[];
  link?: ProjectLink;
  onSaved: (link: ProjectLink, sync: SyncInfo) => void;
  onCancel: () => void;
}

function LinkEditor({ projectUuid, connections, link, onSaved, onCancel }: LinkEditorProps) {
  const t = useTranslations("integrations.project");
  const providerName = useProviderName();
  const [connectionUuid, setConnectionUuid] = useState(link?.connectionUuid ?? "");
  const [container, setContainer] = useState<Container | null>(
    link ? { id: link.externalContainerId, name: link.externalContainerName ?? link.externalContainerId } : null,
  );
  const [search, setSearch] = useState("");
  const [containers, setContainers] = useState<Container[]>([]);
  const [containersState, setContainersState] = useState<"idle" | "loading" | "ready" | "error">("idle");
  const [statuses, setStatuses] = useState<VendorStatus[]>([]);
  const [statusesState, setStatusesState] = useState<"idle" | "loading" | "ready" | "error">("idle");
  const [selection, setSelection] = useState<Selection>(readStatusMapping(link?.statusMapping));
  const [flags, setFlags] = useState({
    pushEnabled: link?.pushEnabled ?? true,
    pullEnabled: link?.pullEnabled ?? true,
    syncComments: link?.syncComments ?? false,
    importNew: link?.importNew ?? false,
  });
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!connectionUuid) return;
    let cancelled = false;
    setContainersState("loading");
    const timer = setTimeout(async () => {
      const result = await integrationsCall<Container[]>(
        `/api/integrations/connections/${connectionUuid}/containers?q=${encodeURIComponent(search.trim())}`,
      );
      if (cancelled) return;
      if (result.ok) { setContainers(result.data); setContainersState("ready"); } else setContainersState("error");
    }, search ? SEARCH_DEBOUNCE_MS : 0);
    return () => { cancelled = true; clearTimeout(timer); };
  }, [connectionUuid, search]);

  const containerId = container?.id;
  useEffect(() => {
    if (!connectionUuid || !containerId) return;
    let cancelled = false;
    setStatusesState("loading");
    void integrationsCall<VendorStatus[]>(
      `/api/integrations/connections/${connectionUuid}/containers/${encodeURIComponent(containerId)}/statuses`,
    ).then((result) => {
      if (cancelled) return;
      if (result.ok) { setStatuses(result.data); setStatusesState("ready"); } else setStatusesState("error");
    });
    return () => { cancelled = true; };
  }, [connectionUuid, containerId]);

  const options = container && !containers.some((c) => c.id === container.id) ? [container, ...containers] : containers;

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!connectionUuid || !container || saving) return;
    setSaving(true);
    setError("");
    const result = await integrationsCall<{ link: ProjectLink; sync: SyncInfo }>(`/api/projects/${projectUuid}/integrations`, {
      method: "PUT",
      body: { connectionUuid, externalContainerId: container.id, statusMapping: buildStatusMapping(selection), ...flags },
    });
    setSaving(false);
    if (result.ok) onSaved(result.data.link, result.data.sync);
    else setError(result.status === 422 || result.status === 409 ? (result.message ?? t("form.saveFailed")) : t("form.saveFailed"));
  }

  const flagRows = [
    { key: "pushEnabled", label: t("form.push") },
    { key: "pullEnabled", label: t("form.pull") },
    { key: "syncComments", label: t("form.comments"), hint: t("form.commentsHint") },
    { key: "importNew", label: t("form.importNew"), hint: t("form.importNewHint") },
  ] as const;

  return (
    <form onSubmit={save} className="flex flex-col gap-5 rounded-md border border-border p-4">
      <div className="flex flex-col gap-1.5">
        <Label id="link-connection-label">{t("form.connection")}</Label>
        <Select
          value={connectionUuid}
          disabled={!!link}
          onValueChange={(v) => { setConnectionUuid(v); setContainer(null); setStatuses([]); setSelection({}); }}
        >
          <SelectTrigger aria-labelledby="link-connection-label" className="w-full">
            <SelectValue placeholder={t("form.connectionPlaceholder")} />
          </SelectTrigger>
          <SelectContent>
            {connections.map((c) => (
              <SelectItem key={c.uuid} value={c.uuid}>{c.displayName || providerName(c.provider)}</SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>

      {connectionUuid && (
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="link-search">{t("form.search")}</Label>
          <Input id="link-search" value={search} onChange={(e) => setSearch(e.target.value)} autoComplete="off" maxLength={100} />
          <p className="text-[12px] text-muted-foreground">{t("form.searchHint")}</p>
          <Label id="link-container-label" className="mt-2">{t("form.container")}</Label>
          <Select
            value={container?.id ?? ""}
            onValueChange={(id) => {
              const next = options.find((c) => c.id === id) ?? null;
              if (next?.id !== container?.id) { setSelection({}); setStatuses([]); }
              setContainer(next);
            }}
          >
            <SelectTrigger aria-labelledby="link-container-label" className="w-full">
              <SelectValue placeholder={t("form.containerPlaceholder")} />
            </SelectTrigger>
            <SelectContent>
              {options.map((c) => <SelectItem key={c.id} value={c.id}>{c.name}</SelectItem>)}
            </SelectContent>
          </Select>
          <p role={containersState === "error" ? "alert" : "status"} className="text-[12px] text-muted-foreground">
            {containersState === "loading" && t("form.containersLoading")}
            {containersState === "error" && <span className="text-destructive">{t("form.containersFailed")}</span>}
            {containersState === "ready" && containers.length === 0 && t("form.containersEmpty")}
          </p>
        </div>
      )}

      {container && (
        <fieldset className="flex flex-col gap-2">
          <legend className="text-sm font-medium">{t("form.statusesTitle")}</legend>
          <p className="text-[12px] text-muted-foreground">{t("form.statusesHint")}</p>
          {statusesState === "loading" && <p role="status" className="text-[12px] text-muted-foreground">{t("form.statusesLoading")}</p>}
          {statusesState === "error" && <p role="alert" className="text-[12px] text-destructive">{t("form.statusesFailed")}</p>}
          {statusesState === "ready" && (
            <StatusMappingEditor
              statuses={statuses}
              value={selection}
              onChange={(row, id) => setSelection((prev) => ({ ...prev, [row]: id }))}
            />
          )}
        </fieldset>
      )}

      <div className="flex flex-col gap-3">
        {flagRows.map((f) => (
          <div key={f.key} className="flex items-start gap-3">
            <Switch
              id={`flag-${f.key}`}
              checked={flags[f.key]}
              onCheckedChange={(v) => setFlags((prev) => ({ ...prev, [f.key]: v }))}
            />
            <div className="flex flex-col">
              <Label htmlFor={`flag-${f.key}`}>{f.label}</Label>
              {"hint" in f && <span className="text-[12px] text-muted-foreground">{f.hint}</span>}
            </div>
          </div>
        ))}
      </div>

      {error && <p role="alert" className="text-[13px] text-destructive">{error}</p>}
      <div className="flex gap-2">
        <Button type="submit" disabled={!connectionUuid || !container || saving}>
          {saving && <Loader2 className="h-4 w-4 animate-spin" />}
          {saving ? t("form.saving") : t("form.save")}
        </Button>
        <Button type="button" variant="outline" onClick={onCancel}>{t("closeEditor")}</Button>
      </div>
    </form>
  );
}

type LoadState = "loading" | "ready" | "forbidden" | "error";

export function ProjectIntegrationsTab({ projectUuid }: { projectUuid: string }) {
  const t = useTranslations("integrations.project");
  const tc = useTranslations("integrations.common");
  const providerName = useProviderName();
  const [state, setState] = useState<LoadState>("loading");
  const [links, setLinks] = useState<ProjectLink[]>([]);
  const [webhooksReachable, setWebhooksReachable] = useState(false);
  const [connections, setConnections] = useState<Connection[] | null>(null);
  const [enabled, setEnabled] = useState(true);
  const [editing, setEditing] = useState<string | "new" | null>(null);
  const [message, setMessage] = useState<{ kind: "ok" | "error"; text: string } | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [unlinking, setUnlinking] = useState<ProjectLink | null>(null);

  const load = useCallback(async () => {
    setState("loading");
    const result = await integrationsCall<{ links: ProjectLink[]; webhooksReachable: boolean }>(`/api/projects/${projectUuid}/integrations`);
    if (!result.ok) { setState(result.status === 403 ? "forbidden" : "error"); return; }
    setLinks(result.data.links);
    setWebhooksReachable(result.data.webhooksReachable);
    // Listing connections and providers needs company admin; a project admin without it still manages existing links.
    const [providers, list] = await Promise.all([
      integrationsCall<ProvidersPayload>("/api/integrations/providers"),
      integrationsCall<Connection[]>("/api/integrations/connections"),
    ]);
    setEnabled(providers.ok ? providers.data.enabled : true);
    setConnections(list.ok ? list.data : null);
    setState("ready");
  }, [projectUuid]);

  useEffect(() => { void load(); }, [load]);

  const connectionName = (uuid: string) => {
    const c = connections?.find((x) => x.uuid === uuid);
    return c ? c.displayName || providerName(c.provider) : t("unknownConnection");
  };

  async function syncNow(link: ProjectLink) {
    setBusy(link.uuid);
    setMessage(null);
    const result = await integrationsCall<{ queued: number; tasks: number }>(`/api/projects/${projectUuid}/integrations/${link.uuid}/sync`, { method: "POST" });
    setBusy(null);
    setMessage(result.ok ? { kind: "ok", text: t("sync.done", result.data) } : { kind: "error", text: t("sync.failed") });
  }

  async function unlink(link: ProjectLink) {
    setUnlinking(null);
    setBusy(link.uuid);
    setMessage(null);
    const result = await integrationsCall<{ deleted: boolean }>(`/api/projects/${projectUuid}/integrations/${link.uuid}`, { method: "DELETE" });
    setBusy(null);
    if (result.ok) setLinks((prev) => prev.filter((l) => l.uuid !== link.uuid));
    else setMessage({ kind: "error", text: t("unlink.failed") });
  }

  if (state === "loading") {
    return <p role="status" className="flex items-center gap-2 text-[12px] text-muted-foreground"><Loader2 className="h-3.5 w-3.5 animate-spin" />{tc("loading")}</p>;
  }
  if (state === "forbidden") return <p className="text-[13px] text-muted-foreground">{t("adminOnly")}</p>;
  if (state === "error") {
    return (
      <div role="alert" className="flex flex-col items-start gap-2">
        <p className="text-[13px] text-destructive">{t("loadFailed")}</p>
        <Button variant="outline" size="sm" onClick={() => void load()}>{tc("retry")}</Button>
      </div>
    );
  }

  // GitHub connections link pull requests to tasks; they are not trackers a project can be mirrored to.
  const activeConnections = (connections ?? []).filter((c) => c.status === "active" && c.provider !== "github");
  const flagBadges = (l: ProjectLink) => [
    l.pushEnabled && t("flags.push"), l.pullEnabled && t("flags.pull"), l.syncComments && t("flags.comments"), l.importNew && t("flags.import"),
  ].filter(Boolean) as string[];

  return (
    <div className="flex flex-col gap-4">
      <div>
        <h3 className="text-base font-semibold">{t("title")}</h3>
        <p className="text-[13px] text-muted-foreground">{t("description")}</p>
      </div>
      {!enabled && <p role="alert" className="text-[13px] text-destructive">{t("disabled")}</p>}
      {connections === null && <p className="text-[12px] text-muted-foreground">{t("connectionsUnavailable")}</p>}
      {message && <p role={message.kind === "error" ? "alert" : "status"} className={`text-[13px] ${message.kind === "error" ? "text-destructive" : ""}`}>{message.text}</p>}

      {links.length === 0 && <p className="text-[13px] text-muted-foreground">{t("empty")}</p>}
      <ul className="flex flex-col gap-3">
        {links.map((l) => (
          <li key={l.uuid} className="flex flex-col gap-3 rounded-md border border-border p-3">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-medium">{t("linkedTo", { connection: connectionName(l.connectionUuid), container: l.externalContainerName ?? l.externalContainerId })}</span>
              {flagBadges(l).map((b) => <Badge key={b} variant="secondary">{b}</Badge>)}
            </div>
            <p className="text-[12px] text-muted-foreground">
              {l.webhookRegistered ? t("mode.webhook") : webhooksReachable ? t("mode.polling") : t("mode.pollingUnreachable")}
              {l.lastPolledAt && ` ${t("lastPolled", { date: formatDateTime(l.lastPolledAt) })}`}
            </p>
            <div className="flex flex-wrap gap-2">
              <Button size="sm" variant="outline" disabled={busy === l.uuid} onClick={() => void syncNow(l)}>
                {busy === l.uuid ? t("sync.syncing") : t("sync.now")}
              </Button>
              <Button size="sm" variant="outline" onClick={() => setEditing(editing === l.uuid ? null : l.uuid)} disabled={connections === null}>
                {t("edit")}
              </Button>
              <Button size="sm" variant="outline" disabled={busy === l.uuid} onClick={() => setUnlinking(l)}>{t("unlink.button")}</Button>
            </div>
            {editing === l.uuid && connections && (
              <LinkEditor
                projectUuid={projectUuid}
                connections={connections}
                link={l}
                onCancel={() => setEditing(null)}
                onSaved={(saved, sync) => {
                  setLinks((prev) => prev.map((x) => (x.uuid === saved.uuid ? saved : x)));
                  setEditing(null);
                  setMessage({ kind: "ok", text: `${t("form.saved")} ${sync.mode === "webhook" ? t("mode.webhook") : (sync.reason ?? t("mode.polling"))}` });
                }}
              />
            )}
          </li>
        ))}
      </ul>

      {enabled && connections !== null && (
        activeConnections.length === 0 ? (
          <p className="text-[13px] text-muted-foreground">{t("noConnections")}</p>
        ) : editing === "new" ? (
          <LinkEditor
            projectUuid={projectUuid}
            connections={activeConnections}
            onCancel={() => setEditing(null)}
            onSaved={(saved, sync) => {
              setLinks((prev) => [...prev.filter((x) => x.uuid !== saved.uuid), saved]);
              setEditing(null);
              setMessage({ kind: "ok", text: `${t("form.saved")} ${sync.mode === "webhook" ? t("mode.webhook") : (sync.reason ?? t("mode.polling"))}` });
            }}
          />
        ) : (
          <div><Button variant="outline" onClick={() => setEditing("new")}>{t("add")}</Button></div>
        )
      )}

      <AlertDialog open={unlinking !== null} onOpenChange={(open) => { if (!open) setUnlinking(null); }}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{t("unlink.title")}</AlertDialogTitle>
            <AlertDialogDescription>
              {t("unlink.description", { container: unlinking?.externalContainerName ?? unlinking?.externalContainerId ?? "" })}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>{tc("cancel")}</AlertDialogCancel>
            <AlertDialogAction onClick={() => unlinking && void unlink(unlinking)}>{t("unlink.confirm")}</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
