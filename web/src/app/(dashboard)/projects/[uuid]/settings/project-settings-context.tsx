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

  // In-app links outside the settings tabs (workspace sidebar, project bar) never call
  // requestNavigate, so intercept same-origin anchor clicks in the capture phase while dirty.
  // shortcut: the browser back button is not intercepted, only beforeunload covers hard exits.
  useEffect(() => {
    if (!dirty) return;
    const onClick = (e: MouseEvent) => {
      if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
      const anchor = (e.target as Element | null)?.closest?.("a[href]") as HTMLAnchorElement | null;
      if (!anchor || (anchor.target && anchor.target !== "_self") || anchor.hasAttribute("download")) return;
      const url = new URL(anchor.href, window.location.href);
      if (url.origin !== window.location.origin) return;
      if (url.pathname === window.location.pathname && url.search === window.location.search) return;
      e.preventDefault();
      e.stopPropagation();
      if (!busy) setPending(url.pathname + url.search + url.hash);
    };
    document.addEventListener("click", onClick, true);
    return () => document.removeEventListener("click", onClick, true);
  }, [dirty, busy]);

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
