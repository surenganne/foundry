import { requireProjectPageAccess } from "../../access-guard";
import { TeamPane } from "../team-pane";

export default async function ProjectSettingsTeamPage({ params }: { params: Promise<{ uuid: string }> }) {
  const { uuid: projectUuid } = await params;
  await requireProjectPageAccess(projectUuid);
  return <TeamPane projectUuid={projectUuid} />;
}
