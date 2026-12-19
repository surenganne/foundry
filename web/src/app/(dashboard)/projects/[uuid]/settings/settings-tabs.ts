export const PROJECT_SETTINGS_TABS = ["general", "access", "team", "integrations"] as const;
export type ProjectSettingsTab = (typeof PROJECT_SETTINGS_TABS)[number];

/** Path segment under /projects/[uuid]/settings ("" = General). */
export const TAB_SEGMENT: Record<ProjectSettingsTab, string> = {
  general: "",
  access: "/access",
  team: "/team",
  integrations: "/integrations",
};

/**
 * Maps the legacy `?settings=` deep link to the new route. `agent-cwds` lives on
 * General; unknown or missing values fall back to General.
 */
export function legacySettingsPath(projectUuid: string, value: string | null | undefined): string {
  const tab = PROJECT_SETTINGS_TABS.find((t) => t === value) ?? "general";
  return `/projects/${projectUuid}/settings${TAB_SEGMENT[tab]}`;
}
