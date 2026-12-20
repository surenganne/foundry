"use client";

import { useState, useCallback } from "react";
import { useRouter } from "@/hooks/use-progress-router";
import { useTranslations } from "next-intl";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { AgentAvatar } from "@/components/ui/agent-avatar";
import { AnimatePresence } from "framer-motion";
import { TONE_BADGE, TONE_SOLID } from "@/lib/status-tone";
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
      {/* Step rail */}
      <aside className="flex w-full shrink-0 flex-col justify-between border-b border-border bg-card px-6 py-5 lg:w-72 lg:border-b-0 lg:border-r lg:px-6 lg:py-8">
        <div className="flex flex-col gap-6 lg:gap-8">
          <div className="flex items-center justify-between lg:block">
            <div className="flex items-center gap-3">
              <img src="/foundry-icon.png" alt="" className="h-9 w-9 rounded-lg" />
              <div>
                <div className="text-base font-semibold tracking-tight text-foreground">Foundry</div>
                <div className="text-xs text-muted-foreground">AI-DLC Workspace Setup</div>
              </div>
            </div>

            {!isCompletionStep && (
              <Button variant="ghost" size="sm" onClick={handleSkip} className="text-xs text-muted-foreground lg:hidden">
                {t("skip")}
              </Button>
            )}
          </div>

          <div className="lg:hidden">
            <StepIndicator currentStep={currentStep} totalSteps={TOTAL_STEPS} orientation="horizontal" />
          </div>

          <div className="hidden lg:block">
            <StepIndicator currentStep={currentStep} totalSteps={TOTAL_STEPS} orientation="vertical" />
          </div>

          {createdAgent && (
            <div className="hidden rounded-lg border border-border bg-background p-3 lg:block">
              <div className="mb-2 flex items-center justify-between">
                <span className="text-xs font-medium text-muted-foreground">Active agent</span>
                <span className={`inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-xs font-medium ${connectionVerified ? TONE_BADGE.success : TONE_BADGE.warning}`}>
                  <span aria-hidden className={`h-1.5 w-1.5 rounded-full ${connectionVerified ? TONE_SOLID.success : TONE_SOLID.warning}`} />
                  {connectionVerified ? "Connected" : "Configuring"}
                </span>
              </div>
              <div className="flex items-center gap-2.5">
                <AgentAvatar name={createdAgent.name} size={34} className="rounded-lg" />
                <div className="min-w-0">
                  <div className="truncate text-sm font-medium text-foreground">{createdAgent.name}</div>
                  <div className="mt-1 flex flex-wrap gap-1">
                    {createdAgent.roles.slice(0, 2).map((role) => (
                      <Badge key={role} variant="secondary" className="px-1.5 py-0 text-xs">
                        {role}
                      </Badge>
                    ))}
                  </div>
                </div>
              </div>
            </div>
          )}
        </div>

        <div className="hidden flex-col gap-3 border-t border-border pt-5 lg:flex">
          <p className="text-xs leading-relaxed text-muted-foreground">
            Connect Claude Code, Cursor, Devin, Antigravity, Qoder, or any MCP-compatible IDE.
          </p>
          {!isCompletionStep && (
            <Button variant="ghost" size="sm" onClick={handleSkip} className="w-fit px-0 text-xs text-muted-foreground hover:bg-transparent hover:text-foreground">
              {t("skip")}
            </Button>
          )}
        </div>
      </aside>

      <main className="relative flex flex-1 flex-col bg-background">
        <div className="flex items-center justify-between border-b border-border px-6 py-3.5 sm:px-10">
          <span className="text-xs text-muted-foreground">
            Step {currentStep + 1} of {TOTAL_STEPS}
          </span>
          <div
            role="progressbar"
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={progressPct}
            className="hidden h-1.5 w-32 overflow-hidden rounded-full bg-secondary sm:block"
          >
            <div className="h-full rounded-full bg-primary transition-all duration-300" style={{ width: `${progressPct}%` }} />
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
