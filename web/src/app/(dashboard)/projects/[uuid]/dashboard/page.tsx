import { redirect } from "next/navigation";
import { legacySettingsPath } from "../settings/settings-tabs";
import { DashboardContent } from "./dashboard-content";
import { requireProjectPageAccess, canViewEntityInProject } from "../access-guard";

interface PageProps {
  params: Promise<{ uuid: string }>;
  searchParams: Promise<{ panel?: string; settings?: string }>;
}

export default async function DashboardPage({ params, searchParams }: PageProps) {
  const { uuid: projectUuid } = await params;
  const { panel, settings } = await searchParams;

  // Legacy deep link from when settings was a dialog.
  if (settings !== undefined) redirect(legacySettingsPath(projectUuid, settings));

  // Only preselect an idea that belongs to this project and is visible to the caller;
  // otherwise drop the selection (the dashboard itself stays reachable).
  let initialSelectedIdeaUuid: string | undefined;
  if (panel) {
    const { auth } = await requireProjectPageAccess(projectUuid);
    if (await canViewEntityInProject(auth, "idea", panel, projectUuid)) {
      initialSelectedIdeaUuid = panel;
    }
  }

  return <DashboardContent projectUuid={projectUuid} initialSelectedIdeaUuid={initialSelectedIdeaUuid} />;
}
