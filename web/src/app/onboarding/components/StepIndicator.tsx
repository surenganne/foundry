"use client";

import { useTranslations } from "next-intl";
import { Check } from "lucide-react";

interface StepIndicatorProps {
  currentStep: number;
  totalSteps: number;
  orientation?: "vertical" | "horizontal";
}

const STEP_KEYS = [
  "welcome",
  "createAgent",
  "copyKey",
  "installGuide",
  "testConnection",
  "completion",
] as const;

export function StepIndicator({
  currentStep,
  totalSteps,
  orientation = "vertical",
}: StepIndicatorProps) {
  const t = useTranslations("onboarding");

  if (orientation === "horizontal") {
    return (
      <ol className="flex w-full items-center gap-1.5" aria-label="Onboarding steps">
        {Array.from({ length: totalSteps }, (_, i) => (
          <li
            key={i}
            aria-current={i === currentStep ? "step" : undefined}
            className={`h-1.5 flex-1 rounded-full transition-colors ${
              i < currentStep ? "bg-primary" : i === currentStep ? "bg-primary/60" : "bg-border"
            }`}
          >
            <span className="sr-only">{t(`steps.${STEP_KEYS[i]}`)}</span>
          </li>
        ))}
      </ol>
    );
  }

  return (
    <ol className="flex flex-col gap-0.5" aria-label="Onboarding steps">
      {Array.from({ length: totalSteps }, (_, i) => {
        const isCompleted = i < currentStep;
        const isCurrent = i === currentStep;
        return (
          <li
            key={i}
            aria-current={isCurrent ? "step" : undefined}
            className={`flex items-center gap-3 rounded-md px-2.5 py-2 text-sm ${
              isCurrent ? "bg-secondary font-medium text-foreground" : isCompleted ? "text-foreground" : "text-muted-foreground"
            }`}
          >
            <span
              className={`flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-xs font-medium ${
                isCompleted
                  ? "bg-primary text-primary-foreground"
                  : isCurrent
                    ? "border border-primary text-primary"
                    : "border border-border"
              }`}
            >
              {isCompleted ? <Check className="h-3 w-3" aria-hidden /> : i + 1}
            </span>
            {t(`steps.${STEP_KEYS[i]}`)}
          </li>
        );
      })}
    </ol>
  );
}
