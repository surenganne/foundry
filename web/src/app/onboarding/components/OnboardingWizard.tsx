"use client";

import { useState, useCallback } from "react";
import { useRouter } from "@/hooks/use-progress-router";
import { useTranslations } from "next-intl";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { AgentAvatar } from "@/components/ui/agent-avatar";
import { AnimatePresence } from "framer-motion";
import { StepIndicator } from "./StepIndicator";
import { WelcomeStep } from "./WelcomeStep";
import { CreateAgentStep } from "./CreateAgentStep";
import { CopyKeyStep } from "./CopyKeyStep";
import { InstallGuideStep } from "./InstallGuideStep";
import { TestConnectionStep } from "./TestConnectionStep";
import { CompletionStep } from "./CompletionStep";

const TOTAL_STEPS = 6;

interface CreatedAgent {
  uuid: string;
  name: string;
  roles: string[];
  permissions: string[];
}

export function OnboardingWizard() {
  const router = useRouter();
  const t = useTranslations("onboarding");

  const [currentStep, setCurrentStep] = useState(0);
  const [createdAgent, setCreatedAgent] = useState<CreatedAgent | null>(null);
  const [apiKey, setApiKey] = useState<string | null>(null);
  const [selectedClient, setSelectedClient] = useState<string | null>(null);
  const [connectionVerified, setConnectionVerified] = useState(false);

  const handleNext = useCallback(() => {
    setCurrentStep((prev) => Math.min(prev + 1, TOTAL_STEPS - 1));
  }, []);

  const handleBack = useCallback(() => {
    setCurrentStep((prev) => Math.max(prev - 1, 0));
  }, []);

  const handleSkip = useCallback(() => {
    localStorage.setItem("foundry_onboarding_completed", "skipped");
    router.push("/projects");
  }, [router]);

  // Keep setter available for future steps
  void setSelectedClient;

  const handleAgentCreated = useCallback(
    (agent: CreatedAgent, key: string) => {
      setCreatedAgent(agent);
      setApiKey(key);
    },
    []
  );

  const handleConnectionVerified = useCallback(() => {
    setConnectionVerified(true);
    setCurrentStep(5); // Advance to CompletionStep
  }, []);

  const isCompletionStep = currentStep === TOTAL_STEPS - 1;
  const progressPct = Math.round(((currentStep + 1) / TOTAL_STEPS) * 100);

  return (
    <div className="flex min-h-screen w-full flex-col lg:flex-row">
      {/* Left Obsidian Brand & Progress Rail */}
      <aside className="relative flex w-full shrink-0 flex-col justify-between overflow-hidden border-b border-white/10 bg-[#0F1215] px-6 py-5 text-slate-100 lg:w-80 lg:border-b-0 lg:border-r lg:px-7 lg:py-8">
        {/* Subtle Forged Emerald ambient glow */}
        <div
          aria-hidden
          className="pointer-events-none absolute -left-24 -top-24 h-64 w-64 rounded-full bg-emerald-500/15 blur-3xl"
        />

        <div className="relative z-10 flex flex-col gap-6 lg:gap-9">
          {/* Brand header */}
          <div className="flex items-center justify-between lg:block">
            <div className="flex items-center gap-3">
              <img
                src="/foundry-icon.png"
                alt="Foundry"
                className="h-9 w-9 rounded-lg ring-1 ring-white/15"
              />
              <div>
                <div className="text-base font-semibold tracking-tight text-white">
                  Foundry
                </div>
                <div className="text-[11px] font-medium text-emerald-400/90">
                  AI-DLC Workspace Setup
                </div>
              </div>
            </div>

            {/* Mobile skip button */}
            {!isCompletionStep && (
              <Button
                variant="ghost"
                size="sm"
                onClick={handleSkip}
                className="text-xs text-slate-400 hover:bg-white/5 hover:text-white lg:hidden"
              >
                {t("skip")}
              </Button>
            )}
          </div>

          {/* Mobile compact progress bar */}
          <div className="lg:hidden">
            <StepIndicator
              currentStep={currentStep}
              totalSteps={TOTAL_STEPS}
              orientation="horizontal"
            />
          </div>

          {/* Desktop vertical timeline */}
          <div className="hidden lg:block">
            <StepIndicator
              currentStep={currentStep}
              totalSteps={TOTAL_STEPS}
              orientation="vertical"
            />
          </div>

          {/* Live agent identity card once created */}
          {createdAgent && (
            <div className="hidden rounded-xl border border-white/10 bg-white/[0.04] p-3.5 lg:block">
              <div className="mb-2 flex items-center justify-between">
                <span className="text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                  Active Agent
                </span>
                <span
                  className={`inline-flex items-center gap-1 text-[10px] font-medium ${
                    connectionVerified ? "text-emerald-400" : "text-amber-300"
                  }`}
                >
                  <span
                    className={`h-1.5 w-1.5 rounded-full ${
                      connectionVerified ? "bg-emerald-400" : "bg-amber-300"
                    }`}
                  />
                  {connectionVerified ? "Connected" : "Configuring"}
                </span>
              </div>
              <div className="flex items-center gap-2.5">
                <AgentAvatar
                  name={createdAgent.name}
                  size={34}
                  className="rounded-lg"
                />
                <div className="min-w-0">
                  <div className="truncate text-sm font-medium text-white">
                    {createdAgent.name}
                  </div>
                  <div className="mt-1 flex flex-wrap gap-1">
                    {createdAgent.roles.slice(0, 2).map((role) => (
                      <Badge
                        key={role}
                        variant="secondary"
                        className="border-0 bg-white/10 px-1.5 py-0 text-[10px] text-slate-200"
                      >
                        {role}
                      </Badge>
                    ))}
                  </div>
                </div>
              </div>
            </div>
          )}
        </div>

        {/* Desktop footer */}
        <div className="relative z-10 hidden flex-col gap-3 border-t border-white/10 pt-5 lg:flex">
          <p className="text-xs leading-relaxed text-slate-400">
            Connect Claude Code, Cursor, Devin, Antigravity, Qoder, or any MCP-compatible IDE.
          </p>
          {!isCompletionStep && (
            <Button
              variant="ghost"
              size="sm"
              onClick={handleSkip}
              className="w-fit px-0 text-xs text-slate-400 hover:bg-transparent hover:text-emerald-400"
            >
              {t("skip")}
            </Button>
          )}
        </div>
      </aside>

      {/* Right Main Workspace Stage */}
      <main className="relative flex flex-1 flex-col bg-background">
        {/* Top subtle progress header */}
        <div className="flex items-center justify-between border-b border-border/60 px-6 py-3.5 sm:px-10">
          <span className="font-mono text-xs text-muted-foreground">
            STEP 0{currentStep + 1} / 0{TOTAL_STEPS}
          </span>
          <div className="flex items-center gap-3">
            <div className="hidden h-1.5 w-32 overflow-hidden rounded-full bg-secondary sm:block">
              <div
                className="h-full rounded-full bg-primary transition-all duration-300"
                style={{ width: `${progressPct}%` }}
              />
            </div>
            <span className="font-mono text-xs font-medium text-foreground">
              {progressPct}%
            </span>
          </div>
        </div>

        {/* Centered step stage */}
        <div className="flex flex-1 items-center justify-center px-5 py-8 sm:px-10 sm:py-12">
          <div className="flex w-full max-w-2xl flex-col items-center">
            <AnimatePresence mode="wait">
              {currentStep === 0 && (
                <WelcomeStep key="welcome" onNext={handleNext} />
              )}
              {currentStep === 1 && (
                <CreateAgentStep
                  key="createAgent"
                  onNext={handleNext}
                  onAgentCreated={handleAgentCreated}
                />
              )}
              {currentStep === 2 && (
                <CopyKeyStep key="copyKey" onNext={handleNext} apiKey={apiKey} />
              )}
              {currentStep === 3 && (
                <InstallGuideStep
                  key="installGuide"
                  apiKey={apiKey}
                  onNext={handleNext}
                  onBack={handleBack}
                />
              )}
              {currentStep === 4 && (
                <TestConnectionStep
                  key="testConnection"
                  onNext={handleNext}
                  onBack={handleBack}
                  agentUuid={createdAgent?.uuid ?? null}
                  agentName={createdAgent?.name ?? null}
                  onConnectionVerified={handleConnectionVerified}
                />
              )}
              {currentStep === 5 && (
                <CompletionStep key="completion" createdAgent={createdAgent} />
              )}
            </AnimatePresence>
          </div>
        </div>
      </main>
    </div>
  );
}
