import { requireProjectPageAccess } from "../../access-guard";
import { ProjectIntegrationsTab } from "@/components/integrations/project-integrations-tab";

export default async function ProjectSettingsIntegrationsPage({ params }: { params: Promise<{ uuid: string }> }) {
  const { uuid: projectUuid } = await params;
  await requireProjectPageAccess(projectUuid);
  return <ProjectIntegrationsTab projectUuid={projectUuid} />;
}
