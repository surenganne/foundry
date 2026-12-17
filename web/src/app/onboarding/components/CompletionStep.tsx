"use client";

import { useEffect, useState } from "react";
import { useRouter } from "@/hooks/use-progress-router";
import { useTranslations } from "next-intl";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { CheckCircle2, FolderKanban, Settings, Sparkles } from "lucide-react";
import { motion } from "framer-motion";
import { fadeInUp } from "@/lib/animation";
import { AgentAvatar } from "@/components/ui/agent-avatar";
import { DaemonConnectCta } from "@/components/agent-presence";
import { AGENT_TEAM_PRESETS } from "@/lib/agent-team-presets";
import { authFetch } from "@/lib/auth-client";

// Optional starter team offered after setup. Uses the recommended preset.
const STARTER_PRESET = AGENT_TEAM_PRESETS.find((preset) => preset.recommended) ?? AGENT_TEAM_PRESETS[0];
type StarterState = "idle" | "deploying" | "deployed" | "failed" | "skipped";

interface CompletionStepProps {
  createdAgent: {
    name: string;
    roles: string[];
    permissions: string[];
  } | null;
}

export function CompletionStep({ createdAgent }: CompletionStepProps) {
  const router = useRouter();
  const t = useTranslations("onboarding");
  const tAgent = useTranslations("agent.permissions");
  const tStarter = useTranslations("settings.teams.starter");
  const [starterState, setStarterState] = useState<StarterState>("idle");

  useEffect(() => {
    localStorage.setItem("foundry_onboarding_completed", "done");
  }, []);

  const presetLabel = (() => {
    if (!createdAgent) return null;
    if (createdAgent.roles.includes("admin_agent")) return tAgent("presetAdmin");
    if (createdAgent.roles.includes("pm_agent")) return tAgent("presetPm");
    if (createdAgent.roles.includes("developer_agent")) return tAgent("presetDev");
    return tAgent("presetCustom");
  })();

  async function deployStarter() {
    if (!STARTER_PRESET || starterState === "deploying") return;
    setStarterState("deploying");
    try {
      const response = await authFetch("/api/agent-teams/presets", {
        method: "POST",
        cache: "no-store",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ presetId: STARTER_PRESET.id }),
      });
      const result = await response.json();
      if (!response.ok || !result.success) throw new Error("starter team deploy failed");
      setStarterState("deployed");
    } catch {
      setStarterState("failed");
    }
  }

  return (
    <motion.div
      variants={fadeInUp}
      initial="initial"
      animate="animate"
      exit="exit"
      className="flex w-full max-w-lg flex-col items-center gap-8"
    >
      {/* Success icon */}
      <div className="flex flex-col items-center gap-3 text-center">
        <div className="flex h-16 w-16 items-center justify-center rounded-full bg-primary/10">
          <CheckCircle2 className="h-10 w-10 text-primary" />
        </div>
        <h1 className="text-2xl font-semibold text-foreground">
          {t("completion.title")}
        </h1>
        <p className="max-w-md text-sm text-muted-foreground">
          {t("completion.description")}
        </p>
      </div>

      {/* Summary card */}
      {createdAgent && (
        <Card className="w-full">
          <CardContent className="p-6">
            {/* The created agent's avatar (same seed as the create preview /
                test-connection step) — visual continuity across the wizard. */}
            <div className="mb-4 flex justify-center">
              <AgentAvatar
                name={createdAgent.name}
                size={48}
                className="rounded-2xl"
              />
            </div>
            <h3 className="mb-3 text-sm font-medium text-foreground">
              {t("completion.summary")}
            </h3>
            <div className="space-y-2 text-sm text-muted-foreground">
              <div className="flex justify-between">
                <span>{t("completion.agentName")}</span>
                <span className="font-medium text-foreground">
                  {createdAgent.name}
                </span>
              </div>
              <div className="flex justify-between">
                <span>{t("completion.agentPreset")}</span>
                <span className="font-medium text-foreground">
                  {presetLabel}
                </span>
              </div>
              {createdAgent.roles.length === 0 &&
                createdAgent.permissions.length > 0 && (
                  <div className="flex justify-between">
                    <span>{t("completion.agentPermissions")}</span>
                    <span className="font-medium text-foreground">
                      {t("completion.permissionsCount", {
                        count: createdAgent.permissions.length,
                      })}
                    </span>
                  </div>
                )}
            </div>
          </CardContent>
        </Card>
      )}

      {/* Next step: keep the agent online. Installing a plugin only configures a
          one-shot connection — a resident agent that auto-receives dispatched
          work needs a long-lived `foundry daemon`. This is the discoverability
          nudge the completion screen was missing. */}
      <DaemonConnectCta variant="prominent" />

      {/* Optional: a starter team. Skippable; the same presets live in Settings → Agent Teams. */}
      {STARTER_PRESET && starterState !== "skipped" && (
        <Card className="w-full border-dashed">
          <CardContent className="space-y-4 p-6">
            <div className="flex items-start gap-3">
              <Sparkles className="mt-0.5 h-4 w-4 shrink-0 text-primary" aria-hidden="true" />
              <div className="space-y-1">
                <h3 className="text-sm font-medium text-foreground">
                  {t("completion.starterTitle")}
                </h3>
                <p className="text-xs text-muted-foreground">
                  {t("completion.starterDescription")}
                </p>
              </div>
            </div>

            {starterState === "deployed" ? (
              <div role="status" className="flex flex-wrap items-center justify-between gap-2 rounded-lg bg-muted/50 p-3 text-sm text-foreground">
                <span>{t("completion.starterDeployed", { name: STARTER_PRESET.name })}</span>
                <Button variant="link" size="sm" className="h-auto p-0" onClick={() => router.push("/settings/teams")}>
                  {t("completion.starterView")}
                </Button>
              </div>
            ) : (
              <>
                <div className="rounded-lg bg-muted/50 p-3">
                  <p className="text-sm font-medium text-foreground">{STARTER_PRESET.name}</p>
                  <p className="text-xs leading-relaxed text-muted-foreground">
                    {tStarter(`presets.${STARTER_PRESET.id}.summary`)}
                  </p>
                </div>
                {starterState === "failed" && (
                  <p role="alert" className="text-xs text-destructive">
                    {t("completion.starterFailed")}
                  </p>
                )}
                <div className="flex flex-wrap items-center gap-2">
                  <Button
                    size="sm"
                    className="gap-2"
                    disabled={starterState === "deploying"}
                    onClick={() => void deployStarter()}
                  >
                    {starterState === "deploying" ? t("completion.starterDeploying") : t("completion.starterDeploy", { name: STARTER_PRESET.name })}
                  </Button>
                  <Button variant="ghost" size="sm" disabled={starterState === "deploying"} onClick={() => setStarterState("skipped")}>
                    {t("completion.starterSkip")}
                  </Button>
                </div>
              </>
            )}
          </CardContent>
        </Card>
      )}

      {/* Action buttons */}
      <div className="flex w-full max-w-xs flex-col gap-3">
        <Button
          size="lg"
          onClick={() => router.push("/projects")}
          className="w-full gap-2"
        >
          <FolderKanban className="h-4 w-4" />
          {t("completion.goToProjects")}
        </Button>
        <Button
          variant="outline"
          size="lg"
          onClick={() => router.push("/settings")}
          className="w-full gap-2"
        >
          <Settings className="h-4 w-4" />
          {t("completion.goToSettings")}
        </Button>
      </div>
    </motion.div>
  );
}
