import { requireProjectPageAccess } from "../access-guard";
import { GeneralPane } from "./general-pane";

export default async function ProjectSettingsGeneralPage({ params }: { params: Promise<{ uuid: string }> }) {
  const { uuid: projectUuid } = await params;
  const { project } = await requireProjectPageAccess(projectUuid);
  return (
    <GeneralPane
      projectUuid={projectUuid}
      projectName={project.name}
      projectDescription={project.description ?? null}
    />
  );
}
