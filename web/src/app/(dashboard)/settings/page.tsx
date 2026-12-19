"use client";

import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";
import { Button } from "@/components/ui/button";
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
import { Plus, Key, X, ChevronDown, ChevronRight, Activity, Bell, Pencil, Rocket } from "lucide-react";
import { useSettingsSection } from "./settings-nav";
import Link from "next/link";
import { AgentCreateForm } from "@/components/AgentCreateForm";
import { AgentAvatar } from "@/components/ui/agent-avatar";
import { UserAvatarSettings } from "@/components/user-avatar-settings";
import { UserNameSettings } from "@/components/user-name-settings";
import { AgentFormFields } from "@/components/AgentFormFields";
import type { AgentPermissionPickerChange } from "@/components/AgentPermissionPicker";
import { Badge } from "@/components/ui/badge";
import { getApiKeysAction, createAgentAndKeyAction, deleteApiKeyAction, getAgentSessionsAction, closeSessionAction, reopenSessionAction, updateAgentAction } from "./actions";
import type { SessionResponse } from "@/types/api";
import { NotificationPreferencesForm } from "@/components/notification-preferences-form";
import { TONE_BADGE } from "@/lib/status-tone";
import { clientLogger } from "@/lib/logger-client";
import { formatDateTime } from "@/lib/format-date";
import { ROLE_PRESETS, type PresetKey } from "@/lib/authz/presets";
import { computeEffectivePermissions } from "@/lib/authz/permissions";
import type { Permission } from "@/lib/authz/types";

// Shared column template for the agents table header and rows.
const AGENT_COLS = "grid-cols-[minmax(0,1.5fr)_8rem_11rem_9rem_auto]";
const AGENT_ROW_COLS = "md:grid-cols-[minmax(0,1.5fr)_8rem_11rem_9rem_auto]";

interface ApiKey {
  uuid: string;
  keyPrefix: string;
  name: string | null;
  lastUsed: string | null;
  expiresAt: string | null;
  createdAt: string;
  roles: string[];
  permissions: string[];
  effectivePermissions: string[];
  agentUuid: string;
  persona: string | null;
}

type EditPreset = PresetKey | "custom";

// A stored agent is treated as preset-mode only when its roles match a single
// preset AND it has no extra custom permissions layered on top. Any extras
// (possible via PATCH /api/agents or a future UI) force Custom mode so the
// edit modal preserves them instead of silently zeroing them out on save.
function deriveEditPreset(
  roles: string[],
  customPermissions: string[],
): EditPreset {
  if (
    roles.length === 1 &&
    roles[0] in ROLE_PRESETS &&
    customPermissions.length === 0
  ) {
    return roles[0] as PresetKey;
  }
  return "custom";
}

export default function SettingsPage() {
  const t = useTranslations();
  const section = useSettingsSection();
  const [apiKeys, setApiKeys] = useState<ApiKey[]>([]);
  const [loading, setLoading] = useState(true);
  const [showModal, setShowModal] = useState(false);
  const [deleteConfirmOpen, setDeleteConfirmOpen] = useState(false);
  const [keyToDelete, setKeyToDelete] = useState<string | null>(null);

  // Session state
  const [expandedSessions, setExpandedSessions] = useState<Record<string, boolean>>({});
  const [agentSessions, setAgentSessions] = useState<Record<string, SessionResponse[]>>({});
  const [loadingSessions, setLoadingSessions] = useState<Record<string, boolean>>({});

  // Edit modal state
  const [showEditModal, setShowEditModal] = useState(false);
  const [editingKey, setEditingKey] = useState<ApiKey | null>(null);
  const [editName, setEditName] = useState("");
  const [editPreset, setEditPreset] = useState<EditPreset>("custom");
  const [editPermissions, setEditPermissions] = useState<Permission[]>([]);
  const [editPersona, setEditPersona] = useState("");
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    fetchApiKeys();
  }, []);

  const fetchApiKeys = async () => {
    try {
      const result = await getApiKeysAction();
      if (result.success && result.data) {
        setApiKeys(result.data);
      }
    } catch (error) {
      clientLogger.error("Failed to fetch API keys:", error);
    } finally {
      setLoading(false);
    }
  };

  const openDeleteConfirm = (uuid: string) => {
    setKeyToDelete(uuid);
    setDeleteConfirmOpen(true);
  };

  const handleDeleteKey = async () => {
    if (!keyToDelete) return;

    try {
      const result = await deleteApiKeyAction(keyToDelete);
      if (result.success) {
        setApiKeys(apiKeys.filter((k) => k.uuid !== keyToDelete));
      } else {
        clientLogger.error("Failed to delete API key:", result.error);
      }
    } catch (error) {
      clientLogger.error("Failed to delete API key:", error);
    } finally {
      setDeleteConfirmOpen(false);
      setKeyToDelete(null);
    }
  };

  const closeModal = () => {
    setShowModal(false);
  };

  const toggleSessions = async (agentUuid: string) => {
    const isExpanded = expandedSessions[agentUuid];
    setExpandedSessions((prev) => ({ ...prev, [agentUuid]: !isExpanded }));

    if (!isExpanded && !agentSessions[agentUuid]) {
      setLoadingSessions((prev) => ({ ...prev, [agentUuid]: true }));
      const result = await getAgentSessionsAction(agentUuid);
      if (result.success && result.data) {
        setAgentSessions((prev) => ({ ...prev, [agentUuid]: result.data! }));
      }
      setLoadingSessions((prev) => ({ ...prev, [agentUuid]: false }));
    }
  };

  const handleCloseSession = async (sessionUuid: string, agentUuid: string) => {
    const result = await closeSessionAction(sessionUuid);
    if (result.success) {
      setAgentSessions((prev) => ({
        ...prev,
        [agentUuid]: (prev[agentUuid] || []).map((s) =>
          s.uuid === sessionUuid ? { ...s, status: "closed" } : s
        ),
      }));
    }
  };

  const handleReopenSession = async (sessionUuid: string, agentUuid: string) => {
    const result = await reopenSessionAction(sessionUuid);
    if (result.success) {
      setAgentSessions((prev) => ({
        ...prev,
        [agentUuid]: (prev[agentUuid] || []).map((s) =>
          s.uuid === sessionUuid ? { ...s, status: "active", lastActiveAt: new Date().toISOString() } : s
        ),
      }));
    }
  };

  // Edit modal helpers
  const openEditModal = (key: ApiKey) => {
    const preset = deriveEditPreset(key.roles, key.permissions);
    const effective = key.effectivePermissions as Permission[];
    const pickerPermissions: Permission[] =
      preset === "custom" ? effective : [];
    setEditingKey(key);
    setEditName(key.name || "");
    setEditPreset(preset);
    setEditPermissions(pickerPermissions);
    setEditPersona(key.persona || "");
    setShowEditModal(true);
  };

  const closeEditModal = () => {
    setShowEditModal(false);
    setEditingKey(null);
    setEditName("");
    setEditPreset("custom");
    setEditPermissions([]);
    setEditPersona("");
  };

  const handlePickerChange = (next: AgentPermissionPickerChange) => {
    setEditPreset(next.preset);
    setEditPermissions(next.permissions as Permission[]);
  };

  const handleUpdateAgent = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!editingKey || !editName) return;

    // Custom mode persists the full effective set (not a delta). Preset mode
    // persists the role and empty permissions so future preset tweaks are
    // picked up automatically.
    const saveRoles = editPreset === "custom" ? [] : [editPreset];
    const savePermissions =
      editPreset === "custom" ? editPermissions : [];

    setSaving(true);
    try {
      const result = await updateAgentAction({
        agentUuid: editingKey.agentUuid,
        name: editName,
        roles: saveRoles,
        permissions: savePermissions,
        persona: editPersona || null,
      });

      if (result.success) {
        const nextEffective = Array.from(
          computeEffectivePermissions(saveRoles, savePermissions),
        );
        setApiKeys((prev) =>
          prev.map((k) =>
            k.agentUuid === editingKey.agentUuid
              ? {
                  ...k,
                  name: editName,
                  roles: saveRoles,
                  permissions: savePermissions,
                  effectivePermissions: nextEffective,
                  persona: editPersona || null,
                }
              : k
          )
        );
        closeEditModal();
      } else {
        clientLogger.error("Failed to update agent:", result.error);
      }
    } catch (error) {
      clientLogger.error("Failed to update agent:", error);
    } finally {
      setSaving(false);
    }
  };

  if (loading) {
    return (
      <div className="space-y-2" aria-busy="true">
        <p role="status" className="sr-only">{t("common.loading")}</p>
        <div className="h-9 w-64 animate-pulse rounded-md bg-secondary" aria-hidden />
        <div className="h-48 animate-pulse rounded-lg bg-secondary" aria-hidden />
      </div>
    );
  }

  if (section === "account") {
    return (
      <div className="space-y-4">
        <div>
          <h2 className="text-lg font-semibold tracking-tight text-foreground">
            {t("settings.section.accountTitle")}
          </h2>
          <p className="mt-1 text-sm text-muted-foreground">
            {t("settings.section.accountDesc")}
          </p>
        </div>
        <div className="overflow-hidden rounded-lg border border-border bg-card">
          <div className="border-b border-border px-4 py-3">
            <UserAvatarSettings />
          </div>
          <div className="px-4 py-3">
            <UserNameSettings />
          </div>
        </div>
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-border bg-secondary/40 px-4 py-3">
          <div className="min-w-0">
            <p className="text-sm font-medium text-foreground">{t("settings.setupGuide")}</p>
            <p className="mt-0.5 text-sm text-muted-foreground">{t("settings.setupGuideDesc")}</p>
          </div>
          <Button variant="outline" size="sm" asChild>
            <Link href="/onboarding">
              <Rocket className="mr-2 h-4 w-4" aria-hidden />
              {t("settings.section.setupGuide")}
            </Link>
          </Button>
        </div>
      </div>
    );
  }

  if (section === "notifications") {
    return (
      <div className="space-y-4">
        <div>
          <h2 className="text-lg font-semibold tracking-tight text-foreground">
            {t("settings.section.notificationsTitle")}
          </h2>
          <p className="mt-1 text-sm text-muted-foreground">
            {t("settings.section.notificationsDesc")}
          </p>
        </div>
        <div className="rounded-lg border border-border bg-card p-4">
          <div className="mb-4 flex items-center gap-2">
            <Bell className="h-4 w-4 text-primary" aria-hidden />
            <h3 className="text-sm font-medium text-foreground">
              {t("notifications.preferences.title")}
            </h3>
          </div>
          <p className="mb-5 text-sm text-muted-foreground">
            {t("notifications.preferences.description")}
          </p>
          <NotificationPreferencesForm />
        </div>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
        <div className="flex min-w-0 flex-wrap items-baseline gap-x-3">
          <h2 className="text-lg font-semibold tracking-tight text-foreground">
            {t("settings.section.agentsTitle")}
          </h2>
          <p className="text-sm text-muted-foreground">
            {t("settings.section.agentsDesc")}
          </p>
        </div>
        <Button size="sm" onClick={() => setShowModal(true)}>
          <Plus className="mr-1.5 h-4 w-4" aria-hidden />
          {t("settings.createApiKey")}
        </Button>
      </div>

      {apiKeys.length === 0 ? (
        <div className="rounded-lg border border-dashed border-border bg-card px-6 py-8 text-center">
          <Key className="mx-auto mb-2 h-5 w-5 text-muted-foreground" aria-hidden />
          <p className="text-sm text-muted-foreground">{t("settings.noApiKeys")}</p>
          <Button className="mt-3" size="sm" onClick={() => setShowModal(true)}>
            <Plus className="mr-1.5 h-4 w-4" aria-hidden />
            {t("settings.createApiKey")}
          </Button>
        </div>
      ) : (
        <div className="overflow-hidden rounded-lg border border-border bg-card">
          <div className={`hidden bg-secondary/40 px-4 py-1.5 text-xs text-muted-foreground md:grid ${AGENT_COLS} md:gap-3`}>
            <span>{t("settings.columnAgent")}</span>
            <span>{t("settings.columnKey")}</span>
            <span>{t("settings.created")}</span>
            <span>{t("sessions.title")}</span>
            <span aria-hidden />
          </div>
          <ul className="divide-y divide-border border-t border-border">
            {apiKeys.map((key) => (
              <li key={key.uuid} className="px-4 py-2">
                <div className={`grid grid-cols-[minmax(0,1fr)_auto] items-center gap-3 ${AGENT_ROW_COLS}`}>
                  <div className="flex min-w-0 items-center gap-2.5">
                    {key.name ? (
                      <AgentAvatar name={key.name} size={28} className="rounded-md" />
                    ) : (
                      <div
                        className={`flex h-7 w-7 items-center justify-center rounded-md ${
                          key.roles.includes("developer_agent")
                            ? "bg-primary/15"
                            : "bg-secondary"
                        }`}
                      >
                        <Key className="h-4 w-4 text-primary" aria-hidden />
                      </div>
                    )}
                    <div className="min-w-0 truncate text-sm font-medium text-foreground">
                      {key.name || key.keyPrefix + "..."}
                    </div>
                  </div>
                  <span className="hidden truncate font-mono text-xs text-muted-foreground md:block">
                    {key.keyPrefix}…
                  </span>
                  <span className="hidden text-xs tabular-nums text-muted-foreground md:block">
                    {formatDateTime(key.createdAt)}
                  </span>
                  <button
                    type="button"
                    onClick={() => toggleSessions(key.agentUuid)}
                    aria-expanded={!!expandedSessions[key.agentUuid]}
                    className="hidden w-fit items-center gap-1.5 rounded-md px-1 py-1 text-xs text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring md:flex"
                  >
                    {expandedSessions[key.agentUuid] ? (
                      <ChevronDown className="h-3.5 w-3.5" aria-hidden />
                    ) : (
                      <ChevronRight className="h-3.5 w-3.5" aria-hidden />
                    )}
                    <span>{t("sessions.title")}</span>
                    {agentSessions[key.agentUuid] && (
                      <Badge variant="secondary" className="ml-0.5 h-4 px-1.5 text-xs tabular-nums">
                        {agentSessions[key.agentUuid].length}
                      </Badge>
                    )}
                  </button>
                  <div className="flex items-center justify-end gap-1.5">
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() => openEditModal(key)}
                    >
                      <Pencil className="mr-1.5 h-3.5 w-3.5" aria-hidden />
                      {t("settings.editAgent")}
                    </Button>
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() => openDeleteConfirm(key.uuid)}
                      className="text-destructive hover:text-destructive"
                    >
                      {t("common.delete")}
                    </Button>
                  </div>
                </div>

                {/* Narrow screens: sessions toggle drops under the row */}
                <button
                  type="button"
                  onClick={() => toggleSessions(key.agentUuid)}
                  aria-expanded={!!expandedSessions[key.agentUuid]}
                  className="mt-1 flex items-center gap-1.5 rounded-md text-xs text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring md:hidden"
                >
                  {expandedSessions[key.agentUuid] ? (
                    <ChevronDown className="h-3.5 w-3.5" aria-hidden />
                  ) : (
                    <ChevronRight className="h-3.5 w-3.5" aria-hidden />
                  )}
                  <Activity className="h-3.5 w-3.5" aria-hidden />
                  <span>{t("sessions.title")}</span>
                  {agentSessions[key.agentUuid] && (
                    <Badge variant="secondary" className="ml-1 h-4 px-1.5 text-xs">
                      {agentSessions[key.agentUuid].length}
                    </Badge>
                  )}
                </button>

                {expandedSessions[key.agentUuid] && (
                  <div className="mt-2 space-y-1.5">
                    {loadingSessions[key.agentUuid] ? (
                      <div className="py-1 text-xs text-muted-foreground">
                        {t("common.loading")}
                      </div>
                    ) : !agentSessions[key.agentUuid]?.length ? (
                      <div className="py-1 text-xs text-muted-foreground">
                        {t("sessions.noSessions")}
                      </div>
                    ) : (
                      agentSessions[key.agentUuid].map((session) => (
                        <div
                          key={session.uuid}
                          className={`flex items-center justify-between rounded-md px-2.5 py-1.5 text-xs ${
                            session.status === "closed"
                              ? "bg-muted/50 text-muted-foreground"
                              : "bg-secondary"
                          }`}
                        >
                          <div className="flex min-w-0 items-center gap-2">
                            <span className="truncate font-medium">{session.name}</span>
                            <Badge
                              variant="outline"
                              className={`h-4 border-0 px-1.5 text-xs ${
                                TONE_BADGE[session.status === "active" ? "success" : "neutral"]
                              }`}
                            >
                              {t(
                                `sessions.status${session.status.charAt(0).toUpperCase()}${session.status.slice(1)}`,
                              )}
                            </Badge>
                            <span className="text-muted-foreground">
                              {t("sessions.checkins", { count: session.checkins.length })}
                            </span>
                          </div>
                          {session.status === "closed" ? (
                            <Button
                              variant="ghost"
                              size="sm"
                              className="h-6 px-2 text-xs text-primary hover:text-primary"
                              onClick={() => handleReopenSession(session.uuid, key.agentUuid)}
                            >
                              {t("sessions.reopen")}
                            </Button>
                          ) : (
                            <Button
                              variant="ghost"
                              size="sm"
                              className="h-6 px-2 text-xs text-destructive hover:text-destructive"
                              onClick={() => handleCloseSession(session.uuid, key.agentUuid)}
                            >
                              {t("sessions.close")}
                            </Button>
                          )}
                        </div>
                      ))
                    )}
                  </div>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}

      {showModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/25 p-4">
          <div className="max-h-[90vh] w-full max-w-2xl overflow-y-auto rounded-2xl bg-card shadow-xl">
            <AgentCreateForm
              createAgentAndKey={createAgentAndKeyAction}
              onAgentCreated={() => {
                fetchApiKeys();
              }}
              onClose={closeModal}
            />
          </div>
        </div>
      )}

      {showEditModal && editingKey && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/25 p-4">
          <div className="max-h-[90vh] w-full max-w-[520px] overflow-y-auto rounded-2xl bg-card shadow-xl">
            <form onSubmit={handleUpdateAgent}>
              <div className="flex items-center justify-between border-b border-border px-6 py-5">
                <h3 className="text-lg font-semibold text-foreground">
                  {t("settings.editAgent")}
                </h3>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  onClick={closeEditModal}
                  className="h-8 w-8"
                >
                  <X className="h-4 w-4" aria-hidden />
                </Button>
              </div>
              <div className="p-6">
                <AgentFormFields
                  name={editName}
                  onNameChange={setEditName}
                  preset={editPreset}
                  permissions={editPermissions}
                  onPermissionsChange={handlePickerChange}
                  persona={editPersona}
                  onPersonaChange={setEditPersona}
                  nameInputId="editName"
                  personaInputId="edit-agent-persona"
                />
              </div>
              <div className="flex justify-end gap-3 border-t border-border px-6 py-4">
                <Button type="button" variant="outline" onClick={closeEditModal}>
                  {t("common.cancel")}
                </Button>
                <Button
                  type="submit"
                  disabled={
                    !editName ||
                    (editPreset === "custom" && editPermissions.length === 0) ||
                    saving
                  }
                >
                  {saving ? t("settings.saving") : t("settings.saveChanges")}
                </Button>
              </div>
            </form>
          </div>
        </div>
      )}

      <AlertDialog open={deleteConfirmOpen} onOpenChange={setDeleteConfirmOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{t("settings.confirmDeleteTitle")}</AlertDialogTitle>
            <AlertDialogDescription>
              {t("settings.confirmDeleteDesc")}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>{t("common.cancel")}</AlertDialogCancel>
            <AlertDialogAction
              onClick={handleDeleteKey}
              className="bg-destructive text-destructive-foreground hover:bg-destructive/90"
            >
              {t("common.delete")}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
