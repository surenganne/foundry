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
      <div className="flex w-full items-center gap-1.5" role="list" aria-label="Onboarding steps">
        {Array.from({ length: totalSteps }, (_, i) => {
          const isCompleted = i < currentStep;
          const isCurrent = i === currentStep;
          return (
            <div
              key={i}
              role="listitem"
              aria-current={isCurrent ? "step" : undefined}
              className="flex flex-1 flex-col gap-1"
            >
              <div
                className={`h-1.5 w-full rounded-full transition-colors duration-300 ${
                  isCompleted
                    ? "bg-emerald-500"
                    : isCurrent
                      ? "bg-emerald-400"
                      : "bg-white/15"
                }`}
              />
            </div>
          );
        })}
      </div>
    );
  }

  return (
    <ol className="flex flex-col gap-1" aria-label="Onboarding steps">
      {Array.from({ length: totalSteps }, (_, i) => {
        const isCompleted = i < currentStep;
        const isCurrent = i === currentStep;

        return (
          <li
            key={i}
            aria-current={isCurrent ? "step" : undefined}
            className="relative flex items-start gap-3.5 pb-5 last:pb-0"
          >
            {/* Vertical connector line */}
            {i < totalSteps - 1 && (
              <span
                aria-hidden
                className={`absolute left-[15px] top-8 h-[calc(100%-24px)] w-px transition-colors duration-300 ${
                  isCompleted ? "bg-emerald-500/70" : "bg-white/10"
                }`}
              />
            )}

            {/* Step node */}
            <span
              className={`relative z-10 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-xs font-semibold transition-all duration-200 ${
                isCompleted
                  ? "bg-emerald-500 text-[#042F23] shadow-sm shadow-emerald-500/25"
                  : isCurrent
                    ? "bg-emerald-500/15 text-emerald-300 ring-1 ring-emerald-400/60"
                    : "bg-white/[0.04] text-slate-400 ring-1 ring-white/10"
              }`}
            >
              {isCompleted ? <Check className="h-4 w-4 stroke-[2.5]" /> : `0${i + 1}`}
            </span>

            {/* Step text */}
            <div className="flex flex-col pt-1">
              <span
                className={`text-sm leading-tight transition-colors ${
                  isCurrent
                    ? "font-semibold text-white"
                    : isCompleted
                      ? "font-medium text-slate-200"
                      : "font-normal text-slate-400"
                }`}
              >
                {t(`steps.${STEP_KEYS[i]}`)}
              </span>
              {isCurrent && (
                <span className="mt-0.5 text-[11px] font-medium text-emerald-400">
                  In progress
                </span>
              )}
            </div>
          </li>
        );
      })}
    </ol>
  );
}
