import type { NextRequest } from "next/server";
import { createAgentTeamFromPreset } from "@/services/agent-team.service";
import { handleAgentTeamRequest, readAgentTeamBody } from "../handler";

export async function POST(request: NextRequest) {
  return handleAgentTeamRequest(request, async (auth) =>
    createAgentTeamFromPreset(auth, await readAgentTeamBody(request)),
  );
}
