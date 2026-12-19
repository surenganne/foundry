"use client";

import { useEffect } from "react";
import { ProjectTeamTab } from "@/components/agent-team/project-team-tab";
import { useProjectSettings } from "./project-settings-context";

export function TeamPane({ projectUuid }: { projectUuid: string }) {
  const { setTeamDirty, setTeamBusy } = useProjectSettings();
  // Leaving the pane drops the draft, so clear the guard flags with it.
  useEffect(() => () => { setTeamDirty(false); setTeamBusy(false); }, [setTeamDirty, setTeamBusy]);
  return <ProjectTeamTab projectUuid={projectUuid} onDirtyChange={setTeamDirty} onBusyChange={setTeamBusy} />;
}
