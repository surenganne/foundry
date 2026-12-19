"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { useTranslations } from "next-intl";
import { useRouter } from "@/hooks/use-progress-router";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import type { ProjectAccessLevel, ProjectVisibility } from "../dashboard/project-access-tab";

export interface ProjectAccessInfo {
  visibility: ProjectVisibility;
  accessLevel: ProjectAccessLevel;
  publicAllowed?: boolean;
}

interface Ctx {
  access: ProjectAccessInfo | null;
  accessFailed: boolean;
  reloadAccess: () => void;
  setVisibility: (v: ProjectVisibility) => void;
  setTeamDirty: (v: boolean) => void;
  setTeamBusy: (v: boolean) => void;
  /** Returns true when navigation may proceed now; otherwise blocks (busy) or asks to discard. */
  requestNavigate: (href: string) => boolean;
}

const ProjectSettingsContext = createContext<Ctx | null>(null);

export function useProjectSettings(): Ctx {
  const ctx = useContext(ProjectSettingsContext);
  if (!ctx) throw new Error("useProjectSettings must be used inside ProjectSettingsProvider");
  return ctx;
}

export function ProjectSettingsProvider({ projectUuid, children }: { projectUuid: string; children: ReactNode }) {
  const t = useTranslations("projectTeam");
  const router = useRouter();
  const [access, setAccess] = useState<ProjectAccessInfo | null>(null);
  const [accessFailed, setAccessFailed] = useState(false);
  const [accessReload, setAccessReload] = useState(0);
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState(false);
  const [pending, setPending] = useState<string | null>(null);

  // The caller's effective access level and the project's visibility drive which settings are
  // editable (private projects: admin only). Re-fetched after member changes in the Access tab.
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const res = await fetch(`/api/projects/${projectUuid}`);
        const body = await res.json();
        if (cancelled) return;
        if (res.ok && body?.success) {
          let publicAllowed = !body.data.groupUuid;
          if (body.data.groupUuid) {
            const groupRes = await fetch(`/api/project-groups/${body.data.groupUuid}`);
            const groupBody = await groupRes.json();
            publicAllowed = groupRes.ok && groupBody?.success && groupBody.data.visibility === "public";
            if (cancelled) return;
          }
          setAccess({ visibility: body.data.visibility, accessLevel: body.data.accessLevel, publicAllowed });
          setAccessFailed(false);
        } else {
          setAccess(null);
          setAccessFailed(true);
        }
      } catch {
        if (!cancelled) {
          setAccess(null);
          setAccessFailed(true);
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [projectUuid, accessReload]);

  // Hard navigations (reload, close tab, external links) while the team draft is unsaved.
  useEffect(() => {
    if (!dirty) return;
    const handler = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", handler);
    return () => window.removeEventListener("beforeunload", handler);
  }, [dirty]);

  const requestNavigate = useCallback(
    (href: string) => {
      if (busy) return false;
      if (dirty) {
        setPending(href);
        return false;
      }
      return true;
    },
    [busy, dirty],
  );

  const value = useMemo<Ctx>(
    () => ({
      access,
      accessFailed,
      reloadAccess: () => setAccessReload((n) => n + 1),
      setVisibility: (visibility) => setAccess((prev) => (prev ? { ...prev, visibility } : prev)),
      setTeamDirty: setDirty,
      setTeamBusy: setBusy,
      requestNavigate,
    }),
    [access, accessFailed, requestNavigate],
  );

  return (
    <ProjectSettingsContext.Provider value={value}>
      {children}
      <AlertDialog open={pending !== null} onOpenChange={(next) => { if (!next) setPending(null); }}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{t("discardTitle")}</AlertDialogTitle>
            <AlertDialogDescription>{t("discardDescription")}</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>{t("keepEditing")}</AlertDialogCancel>
            <AlertDialogAction
              variant="destructive"
              onClick={() => {
                const target = pending;
                setDirty(false);
                setPending(null);
                if (target) router.push(target);
              }}
            >
              {t("discard")}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </ProjectSettingsContext.Provider>
  );
}
