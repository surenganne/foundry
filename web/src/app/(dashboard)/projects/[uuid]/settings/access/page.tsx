import { requireProjectPageAccess } from "../../access-guard";
import { AccessPane } from "../access-pane";

export default async function ProjectSettingsAccessPage({ params }: { params: Promise<{ uuid: string }> }) {
  const { uuid: projectUuid } = await params;
  await requireProjectPageAccess(projectUuid);
  return <AccessPane projectUuid={projectUuid} />;
}
