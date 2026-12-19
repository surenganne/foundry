"use client";

import { useRef, useState } from "react";
import { useTranslations } from "next-intl";
import { Loader2, Lock } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { Separator } from "@/components/ui/separator";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { useRouter } from "@/hooks/use-progress-router";
import {
  ProjectAgentCwdSettings,
  type ProjectAgentCwdSettingsHandle,
} from "@/components/project-agent-cwd-settings";
import { updateProjectAction, deleteProjectAction } from "../actions";
import { useProjectSettings } from "./project-settings-context";

export function GeneralPane({
  projectUuid,
  projectName,
  projectDescription,
}: {
  projectUuid: string;
  projectName: string;
  projectDescription: string | null;
}) {
  const t = useTranslations();
  const router = useRouter();
  const { access, accessFailed } = useProjectSettings();
  const [name, setName] = useState(projectName);
  const [description, setDescription] = useState(projectDescription || "");
  const [saving, setSaving] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const cwdSettingsRef = useRef<ProjectAgentCwdSettingsHandle>(null);
  const [cwdError, setCwdError] = useState<{ agentUuid: string; message: string } | null>(null);

  // Public projects: every company member manages settings. Private: admins only.
  const lockedByAccess = access?.visibility === "private" && access.accessLevel !== "admin";
  // Fail closed: also disabled while access is loading or could not be read.
  const settingsLocked = lockedByAccess || !access;

  const handleSave = async () => {
    setSaving(true);
    setCwdError(null);
    const cwdMutations = await cwdSettingsRef.current?.validate();
    if (!cwdMutations) {
      setSaving(false);
      return;
    }
    const result = await updateProjectAction(projectUuid, {
      name,
      description: description || null,
      agentCwds: {
        upserts: cwdMutations.upserts.map(({ agentUuid, validationRequestUuid }) => ({
          agentUuid,
          validationRequestUuid,
        })),
        clears: cwdMutations.clears,
      },
    });
    setSaving(false);
    if (result.success) {
      window.dispatchEvent(new CustomEvent("project-cwd-updated", { detail: { projectUuid } }));
      toast.success(t("projectSettings.saveSuccess"));
      router.refresh();
    } else if (result.error.agentUuid) {
      setCwdError({ agentUuid: result.error.agentUuid, message: result.error.message });
    } else {
      toast.error(t("projectSettings.saveFailed"));
    }
  };

  const handleDelete = async () => {
    setDeleting(true);
    const result = await deleteProjectAction(projectUuid);
    if (result && !result.success) {
      setDeleting(false);
    }
  };

  return (
    <div className="flex flex-col gap-5">
      {lockedByAccess && (
        <p
          data-testid="settings-locked-hint"
          className="flex items-center gap-2 rounded-lg border border-border bg-muted px-3 py-2 text-xs text-muted-foreground"
        >
          <Lock className="h-3.5 w-3.5 shrink-0" aria-hidden />
          {t("projectAccess.settingsLockedHint")}
        </p>
      )}
      {accessFailed && (
        <p
          data-testid="settings-access-failed"
          role="alert"
          className="rounded-lg border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive"
        >
          {t("projectAccess.loadFailed")}
        </p>
      )}

      <div className="grid items-start gap-x-8 gap-y-5 lg:grid-cols-2">
      <section className="flex flex-col gap-3" aria-labelledby="project-basic-info">
        <h2 id="project-basic-info" className="text-sm font-semibold text-foreground">
          {t("projectSettings.basicInfo")}
        </h2>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="project-name" className="text-xs font-medium text-muted-foreground">
            {t("projectSettings.projectName")}
          </Label>
          <Input
            id="project-name"
            value={name}
            onChange={(e) => setName(e.target.value)}
            disabled={settingsLocked}
            className="h-9"
          />
        </div>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="project-description" className="text-xs font-medium text-muted-foreground">
            {t("projectSettings.description")}
          </Label>
          <Textarea
            id="project-description"
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            disabled={settingsLocked}
            rows={4}
            className="resize-y"
          />
        </div>
      </section>

      <ProjectAgentCwdSettings
        disabled={settingsLocked}
        ref={cwdSettingsRef}
        projectUuid={projectUuid}
        agentError={cwdError}
      />
      </div>

      <Button onClick={handleSave} disabled={saving || settingsLocked || !name.trim()} className="w-fit">
        {saving ? (
          <>
            <Loader2 className="mr-2 h-4 w-4 animate-spin" aria-hidden />
            {t("projectSettings.saving")}
          </>
        ) : (
          t("projectSettings.saveChanges")
        )}
      </Button>

      <Separator />

      <section className="flex flex-col gap-3" aria-labelledby="project-danger-zone">
        <h2 id="project-danger-zone" className="text-sm font-semibold text-destructive">
          {t("projectSettings.dangerZone")}
        </h2>
        <div className="flex flex-wrap items-center justify-between gap-4 rounded-lg border border-destructive/40 bg-destructive/5 px-4 py-3">
          <div className="flex min-w-0 flex-1 flex-col gap-1">
            <span className="text-sm font-semibold text-foreground">{t("projectSettings.deleteTitle")}</span>
            <span className="text-xs text-muted-foreground">{t("projectSettings.deleteDescription")}</span>
            {lockedByAccess && (
              <span className="text-xs text-muted-foreground">{t("projectAccess.deleteLockedHint")}</span>
            )}
          </div>
          <AlertDialog>
            <AlertDialogTrigger asChild>
              <Button variant="destructive" size="sm" disabled={settingsLocked} className="shrink-0">
                {t("common.delete")}
              </Button>
            </AlertDialogTrigger>
            <AlertDialogContent>
              <AlertDialogHeader>
                <AlertDialogTitle>{t("projectOverview.deleteProject")}</AlertDialogTitle>
                <AlertDialogDescription>
                  {t("projectOverview.deleteProjectConfirm", { name: projectName })}
                </AlertDialogDescription>
              </AlertDialogHeader>
              <AlertDialogFooter>
                <AlertDialogCancel>{t("common.cancel")}</AlertDialogCancel>
                <AlertDialogAction variant="destructive" onClick={handleDelete} disabled={deleting}>
                  {deleting ? (
                    <>
                      <Loader2 className="mr-2 h-4 w-4 animate-spin" aria-hidden />
                      {t("common.delete")}
                    </>
                  ) : (
                    t("common.delete")
                  )}
                </AlertDialogAction>
              </AlertDialogFooter>
            </AlertDialogContent>
          </AlertDialog>
        </div>
      </section>
    </div>
  );
}
