"use client";

import { useState, type FormEvent } from "react";
import { useTranslations } from "next-intl";
import { Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { credentialFields, integrationsCall, type Connection, type NewConnection, type ProviderInfo } from "@/lib/integrations";

const NOTICE_FIELDS = ["title", "description", "status", "priority", "storyPoints", "criteria", "link"] as const;

interface ConnectDialogProps {
  provider: ProviderInfo;
  providerName: string;
  onClose: () => void;
  onConnected: (connection: Connection) => void;
}

export function ConnectDialog({ provider, providerName, onClose, onConnected }: ConnectDialogProps) {
  const t = useTranslations("integrations");
  const [acknowledged, setAcknowledged] = useState(false);
  const [displayName, setDisplayName] = useState("");
  // Credential values live only in this state and are wiped the moment the request is built.
  const [values, setValues] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [created, setCreated] = useState<NewConnection | null>(null); // GitHub: shows the webhook secret once
  const github = provider.key === "github"; // reads only: nothing from tasks is sent, so no data-sharing notice
  const fields = credentialFields(provider.key);
  const oauthOffered = provider.authModes.includes("oauth");
  const complete = fields.every((f) => (values[f.name] ?? "").trim() !== "");

  async function submit(event: FormEvent) {
    event.preventDefault();
    if ((!acknowledged && !github) || !complete || busy) return;
    const credentials: Record<string, string> = {};
    for (const f of fields) credentials[f.name === "siteUrl" ? "site" : f.name] = (values[f.name] ?? "").trim();
    const body = {
      provider: provider.key,
      ...(displayName.trim() ? { displayName: displayName.trim() } : {}),
      credentials,
    };
    setValues({});
    setBusy(true);
    setError("");
    const result = await integrationsCall<NewConnection>("/api/integrations/connections", { method: "POST", body });
    setBusy(false);
    if (result.ok && result.data.webhook) setCreated(result.data);
    else if (result.ok) onConnected(result.data);
    else setError(t("connect.failed"));
  }

  const fieldLabel = (name: string) =>
    name === "token" ? t(provider.key === "jira" ? "connect.fields.token" : "connect.fields.tokenAccess") : t(`connect.fields.${name}`);

  if (created?.webhook) {
    const { webhook, ...connection } = created;
    const finish = () => onConnected(connection);
    return (
      <Dialog open onOpenChange={(open) => { if (!open) finish(); }}>
        <DialogContent className="sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>{t("connect.github.webhookTitle")}</DialogTitle>
            <DialogDescription>{t("connect.github.webhookIntro")}</DialogDescription>
          </DialogHeader>
          {webhook.url ? (
            <div className="flex flex-col gap-3">
              <div className="flex flex-col gap-1.5">
                <Label htmlFor="gh-url">{t("connect.github.payloadUrl")}</Label>
                <Input id="gh-url" readOnly value={webhook.url} onFocus={(e) => e.currentTarget.select()} />
              </div>
              <div className="flex flex-col gap-1.5">
                <Label htmlFor="gh-secret">{t("connect.github.secret")}</Label>
                <Input id="gh-secret" readOnly value={webhook.secret} autoComplete="off" onFocus={(e) => e.currentTarget.select()} />
              </div>
              <p className="text-[12px] text-muted-foreground">{t("connect.github.webhookEvents")}</p>
            </div>
          ) : (
            <p className="text-[13px] text-muted-foreground">{t("connect.github.noUrl")}</p>
          )}
          <DialogFooter>
            <Button onClick={finish}>{t("connect.github.done")}</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    );
  }

  return (
    <Dialog open onOpenChange={(open) => { if (!open && !busy) onClose(); }}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>{t("connect.title", { provider: providerName })}</DialogTitle>
          <DialogDescription>{t("connect.description")}</DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="flex flex-col gap-4" autoComplete="off">
          {github ? (
            <p className="rounded-md border border-border bg-secondary/50 p-3 text-[13px] text-muted-foreground">{t("connect.github.hint")}</p>
          ) : (
          <section aria-labelledby="data-sharing-heading" className="rounded-md border border-border bg-secondary/50 p-3 text-[13px]">
            <h3 id="data-sharing-heading" className="font-medium text-foreground">
              {t("connect.notice.heading", { provider: providerName })}
            </h3>
            <p className="mt-1 text-muted-foreground">{t("connect.notice.intro")}</p>
            <ul className="mt-2 list-disc pl-5 text-foreground">
              {NOTICE_FIELDS.map((f) => <li key={f}>{t(`connect.notice.fields.${f}`)}</li>)}
            </ul>
            <p className="mt-2 font-medium text-foreground">{t("connect.notice.never")}</p>
            <div className="mt-3 flex items-start gap-2">
              <Checkbox id="connect-ack" checked={acknowledged} onCheckedChange={(v) => setAcknowledged(v === true)} />
              <Label htmlFor="connect-ack" className="text-[13px] leading-snug">
                {t("connect.acknowledge", { provider: providerName })}
              </Label>
            </div>
          </section>
          )}

          {oauthOffered && (
            <div className="flex flex-col gap-1.5">
              {acknowledged ? (
                <Button asChild variant="outline">
                  <a href={`/api/integrations/oauth/${encodeURIComponent(provider.key)}/start`}>
                    {t("connect.oauth", { provider: providerName })}
                  </a>
                </Button>
              ) : (
                <Button type="button" variant="outline" disabled>
                  {t("connect.oauth", { provider: providerName })}
                </Button>
              )}
              <p className="text-[12px] text-muted-foreground">{t("connect.oauthHint")}</p>
            </div>
          )}

          <div className="flex flex-col gap-1.5">
            <Label htmlFor="connect-name">{t("connect.fields.displayName")}</Label>
            <Input id="connect-name" value={displayName} maxLength={120} onChange={(e) => setDisplayName(e.target.value)} />
          </div>
          {fields.map((f) => (
            <div key={f.name} className="flex flex-col gap-1.5">
              <Label htmlFor={`connect-${f.name}`}>{fieldLabel(f.name)}</Label>
              <Input
                id={`connect-${f.name}`}
                name={f.name}
                type={f.type}
                value={values[f.name] ?? ""}
                autoComplete="off"
                spellCheck={false}
                required
                placeholder={f.name === "siteUrl" ? t("connect.fields.siteUrlPlaceholder") : undefined}
                onChange={(e) => setValues((prev) => ({ ...prev, [f.name]: e.target.value }))}
              />
            </div>
          ))}

          {error && <p role="alert" className="text-[13px] text-destructive">{error}</p>}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose} disabled={busy}>{t("common.cancel")}</Button>
            <Button type="submit" disabled={(!acknowledged && !github) || !complete || busy}>
              {busy && <Loader2 className="h-4 w-4 animate-spin" />}
              {busy ? t("connect.submitting") : t("connect.submit")}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
