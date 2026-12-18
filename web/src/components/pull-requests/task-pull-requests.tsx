"use client";

import { useCallback, useEffect, useState, type KeyboardEvent } from "react";
import { useTranslations } from "next-intl";
import { ExternalLink as ExternalLinkIcon, GitPullRequest, Loader2, RefreshCw, Unlink } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { isImeComposing } from "@/lib/ime";
import { integrationsCall, safeHttpUrl } from "@/lib/integrations";
import { CHECKS_VARIANT, REVIEWS_VARIANT, type TaskPullRequest } from "@/lib/pull-requests";

// Evidence list for one task. Anyone who can see the task can read it; link, unlink and refresh are offered to editors
// (the API enforces the same rule). Task status is never changed by a pull request.
export function TaskPullRequests({ taskUuid, canEdit }: { taskUuid: string; canEdit: boolean }) {
  const t = useTranslations("pullRequests");
  const base = `/api/tasks/${taskUuid}/pull-requests`;
  const [items, setItems] = useState<TaskPullRequest[]>([]);
  const [loadFailed, setLoadFailed] = useState(false);
  const [url, setUrl] = useState("");
  const [busy, setBusy] = useState<"add" | "refresh" | string | null>(null);
  const [message, setMessage] = useState("");

  const load = useCallback(async () => {
    const result = await integrationsCall<TaskPullRequest[]>(base);
    if (result.ok && Array.isArray(result.data)) {
      setItems(result.data);
      setLoadFailed(false);
    } else setLoadFailed(true);
  }, [base]);

  useEffect(() => {
    setItems([]);
    setMessage("");
    void load();
  }, [load]);

  async function add() {
    const value = url.trim();
    if (!value || busy) return;
    setBusy("add");
    setMessage("");
    const result = await integrationsCall<TaskPullRequest>(base, { method: "POST", body: { url: value } });
    setBusy(null);
    if (result.ok) {
      setUrl("");
      await load();
    } else setMessage(result.message || t("addFailed"));
  }

  async function refresh() {
    setBusy("refresh");
    setMessage("");
    const result = await integrationsCall<{ items: TaskPullRequest[]; failed: number }>(`${base}/refresh`, { method: "POST" });
    setBusy(null);
    if (!result.ok) return setMessage(result.message || t("refreshFailed"));
    setItems(result.data.items);
    if (result.data.failed > 0) setMessage(t("refreshPartial", { failed: result.data.failed }));
  }

  async function unlink(pr: TaskPullRequest) {
    setBusy(pr.uuid);
    setMessage("");
    const result = await integrationsCall<{ deleted: boolean }>(`${base}/${pr.uuid}`, { method: "DELETE" });
    setBusy(null);
    if (result.ok) setItems((prev) => prev.filter((p) => p.uuid !== pr.uuid));
    else setMessage(t("unlinkFailed"));
  }

  function onKeyDown(e: KeyboardEvent<HTMLInputElement>) {
    if (e.key !== "Enter" || isImeComposing(e)) return;
    e.preventDefault();
    void add();
  }

  const stateLabel = (pr: TaskPullRequest) => t(`state.${pr.merged ? "merged" : pr.state}`);

  return (
    <div>
      <ul aria-label={t("title")} className="flex flex-col gap-1.5">
        {items.map((pr) => {
          const href = safeHttpUrl(pr.url);
          const name = `${pr.repo}#${pr.number}`;
          return (
            <li key={pr.uuid} className="flex flex-wrap items-center gap-1.5 text-xs">
              <GitPullRequest className="h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
              {href ? (
                <a
                  href={href}
                  target="_blank"
                  rel="noopener noreferrer"
                  aria-label={t("open", { repo: pr.repo, number: pr.number })}
                  className="inline-flex items-center gap-1 font-medium text-foreground hover:underline"
                >
                  {name}
                  <ExternalLinkIcon className="h-3 w-3" aria-hidden="true" />
                </a>
              ) : (
                <span className="font-medium text-foreground">{name}</span>
              )}
              <span className="min-w-0 flex-1 truncate text-muted-foreground" title={pr.title}>{pr.title}</span>
              <Badge variant={pr.merged ? "secondary" : "outline"} className="text-[10px]">{stateLabel(pr)}</Badge>
              {pr.draft && !pr.merged && <Badge variant="outline" className="text-[10px]">{t("state.draft")}</Badge>}
              <Badge variant={CHECKS_VARIANT[pr.checks] ?? "outline"} className="text-[10px]">{t(`checks.${pr.checks}`)}</Badge>
              {pr.reviews !== "none" && (
                <Badge variant={REVIEWS_VARIANT[pr.reviews] ?? "outline"} className="text-[10px]">{t(`reviews.${pr.reviews}`)}</Badge>
              )}
              {canEdit && (
                <Button
                  size="icon"
                  variant="ghost"
                  className="h-6 w-6"
                  disabled={busy !== null}
                  aria-label={t("unlinkNamed", { repo: pr.repo, number: pr.number })}
                  onClick={() => void unlink(pr)}
                >
                  <Unlink className="h-3 w-3" aria-hidden="true" />
                </Button>
              )}
            </li>
          );
        })}
      </ul>
      {items.length === 0 && !loadFailed && <p className="text-xs text-muted-foreground">{t("empty")}</p>}
      {loadFailed && <p role="alert" className="text-xs text-destructive">{t("loadFailed")}</p>}
      {canEdit && (
        <div className="mt-2 flex items-end gap-2">
          <div className="flex min-w-0 flex-1 flex-col gap-1">
            <Label htmlFor={`pr-url-${taskUuid}`} className="sr-only">{t("addLabel")}</Label>
            <Input
              id={`pr-url-${taskUuid}`}
              value={url}
              maxLength={500}
              placeholder={t("addPlaceholder")}
              className="h-8 text-xs"
              onChange={(e) => setUrl(e.target.value)}
              onKeyDown={onKeyDown}
            />
          </div>
          <Button size="sm" variant="outline" className="h-8 text-xs" disabled={busy !== null || !url.trim()} onClick={() => void add()}>
            {busy === "add" && <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" />}
            {busy === "add" ? t("adding") : t("add")}
          </Button>
          <Button size="sm" variant="ghost" className="h-8 gap-1 text-xs" disabled={busy !== null || items.length === 0} onClick={() => void refresh()}>
            <RefreshCw className={`h-3 w-3 ${busy === "refresh" ? "animate-spin" : ""}`} aria-hidden="true" />
            {busy === "refresh" ? t("refreshing") : t("refresh")}
          </Button>
        </div>
      )}
      {message && <p role="alert" className="mt-1 text-xs text-destructive">{message}</p>}
    </div>
  );
}
