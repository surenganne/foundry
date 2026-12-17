"use client";

import { useTranslations } from "next-intl";
import { Button } from "@/components/ui/button";
import {
  Lightbulb,
  FileText,
  CheckSquare,
  Play,
  ShieldCheck,
  PartyPopper,
  ArrowRight,
  ArrowDown,
  CornerDownRight,
  Sparkles,
  type LucideIcon,
} from "lucide-react";
import { motion } from "framer-motion";
import { fadeInUp, staggerContainer, staggerItem } from "@/lib/animation";

interface WelcomeStepProps {
  onNext: () => void;
}

interface PipelineNode {
  icon: LucideIcon;
  key: "idea" | "proposal" | "task" | "execute" | "verify" | "done";
  num: string;
  actor: "Human + AI" | "AI" | "Human" | "Shipped";
}

const TOP_ROW: readonly PipelineNode[] = [
  { icon: Lightbulb, key: "idea", num: "01", actor: "Human + AI" },
  { icon: FileText, key: "proposal", num: "02", actor: "AI" },
  { icon: CheckSquare, key: "task", num: "03", actor: "Human" },
];

const BOTTOM_ROW: readonly PipelineNode[] = [
  { icon: Play, key: "execute", num: "04", actor: "AI" },
  { icon: ShieldCheck, key: "verify", num: "05", actor: "Human" },
  { icon: PartyPopper, key: "done", num: "06", actor: "Shipped" },
];

const ALL_NODES: readonly PipelineNode[] = [...TOP_ROW, ...BOTTOM_ROW];

function FlowNodeCard({
  step,
  label,
}: {
  step: PipelineNode;
  label: string;
}) {
  const Icon = step.icon;
  const isHumanGate = step.actor === "Human";
  const isShipped = step.actor === "Shipped";

  return (
    <motion.div
      variants={staggerItem}
      className={`group relative flex flex-1 flex-col gap-2.5 rounded-xl border bg-card p-3.5 transition-colors ${
        isShipped
          ? "border-primary/40 bg-primary/[0.04]"
          : "border-border hover:border-primary/40"
      }`}
    >
      <div className="flex items-center justify-between gap-2">
        <div
          className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-lg ring-1 ring-inset ${
            isShipped
              ? "bg-primary text-primary-foreground ring-primary/30"
              : "bg-primary/10 text-primary ring-primary/20"
          }`}
        >
          <Icon className="h-4 w-4" />
        </div>
        <span className="font-mono text-[10px] font-medium text-muted-foreground">
          {step.num}
        </span>
      </div>

      <div className="flex items-center justify-between gap-1.5">
        <span className="text-sm font-semibold text-foreground">{label}</span>
        <span
          className={`rounded-full px-1.5 py-0.5 text-[10px] font-medium leading-none ${
            isHumanGate
              ? "bg-amber-500/15 text-amber-700 dark:text-amber-300"
              : isShipped
                ? "bg-primary/15 text-primary"
                : "bg-secondary text-muted-foreground"
          }`}
        >
          {step.actor}
        </span>
      </div>
    </motion.div>
  );
}

function HorizontalConnector() {
  return (
    <div
      aria-hidden
      className="flex shrink-0 items-center text-primary/60"
    >
      <div className="h-px w-3 bg-primary/40 sm:w-4" />
      <ArrowRight className="-ml-1 h-3.5 w-3.5" />
    </div>
  );
}

export function WelcomeStep({ onNext }: WelcomeStepProps) {
  const t = useTranslations("onboarding");

  return (
    <motion.div
      variants={fadeInUp}
      initial="initial"
      animate="animate"
      exit="exit"
      className="flex w-full max-w-2xl flex-col gap-7"
    >
      {/* Hero header */}
      <div className="flex flex-col items-start gap-3">
        <div className="inline-flex items-center gap-1.5 rounded-full border border-primary/25 bg-primary/10 px-3 py-1 text-xs font-medium text-primary">
          <Sparkles className="h-3.5 w-3.5" />
          <span>{t("welcome.pipelineTitle")}</span>
        </div>

        <h1 className="text-3xl font-bold tracking-tight text-foreground sm:text-4xl">
          {t("welcome.title")}
        </h1>

        <p className="text-sm leading-relaxed text-muted-foreground sm:text-base">
          {t("welcome.description")}
        </p>
      </div>

      {/* Connected AI-DLC Flow Diagram */}
      <motion.div
        variants={staggerContainer}
        initial="initial"
        animate="animate"
        className="rounded-2xl border border-border/80 bg-muted/30 p-4 sm:p-5"
      >
        {/* Desktop / tablet: 2-row connected flow with explicit phase bridge */}
        <div className="hidden flex-col gap-3 sm:flex">
          {/* Phase 1: Plan & Approve */}
          <div className="flex items-center justify-between">
            <span className="font-mono text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
              Phase 1 · Plan &amp; Approve
            </span>
          </div>
          <div className="flex items-center gap-1.5">
            {TOP_ROW.map((step, idx) => (
              <div key={step.key} className="flex flex-1 items-center gap-1.5">
                <FlowNodeCard
                  step={step}
                  label={t(`welcome.pipeline.${step.key}`)}
                />
                {idx < TOP_ROW.length - 1 && <HorizontalConnector />}
              </div>
            ))}
          </div>

          {/* Phase Bridge Connector: Task -> Execute */}
          <div className="flex items-center gap-3 px-2 py-0.5">
            <div className="h-px flex-1 bg-gradient-to-r from-transparent via-primary/35 to-primary/40" />
            <div className="inline-flex items-center gap-1.5 rounded-full border border-primary/25 bg-background px-2.5 py-0.5 font-mono text-[10px] font-medium text-primary">
              <CornerDownRight className="h-3 w-3" />
              <span>Approved tasks dispatch to agent</span>
            </div>
            <div className="h-px flex-1 bg-gradient-to-l from-transparent via-primary/35 to-primary/40" />
          </div>

          {/* Phase 2: Build & Verify */}
          <div className="flex items-center justify-between">
            <span className="font-mono text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
              Phase 2 · Build &amp; Verify
            </span>
          </div>
          <div className="flex items-center gap-1.5">
            {BOTTOM_ROW.map((step, idx) => (
              <div key={step.key} className="flex flex-1 items-center gap-1.5">
                <FlowNodeCard
                  step={step}
                  label={t(`welcome.pipeline.${step.key}`)}
                />
                {idx < BOTTOM_ROW.length - 1 && <HorizontalConnector />}
              </div>
            ))}
          </div>
        </div>

        {/* Mobile: clean vertical connected flow */}
        <div className="flex flex-col gap-1.5 sm:hidden">
          {ALL_NODES.map((step, idx) => (
            <div key={step.key} className="flex flex-col items-stretch">
              <FlowNodeCard
                step={step}
                label={t(`welcome.pipeline.${step.key}`)}
              />
              {idx < ALL_NODES.length - 1 && (
                <div
                  aria-hidden
                  className="flex justify-center py-0.5 text-primary/60"
                >
                  <ArrowDown className="h-3.5 w-3.5" />
                </div>
              )}
            </div>
          ))}
        </div>
      </motion.div>

      {/* CTA row */}
      <div className="flex flex-col items-start gap-3 sm:flex-row sm:items-center">
        <Button size="lg" onClick={onNext} className="w-full gap-2 sm:w-auto sm:px-8">
          <span>{t("welcome.getStarted")}</span>
          <ArrowRight className="h-4 w-4" />
        </Button>
        <span className="text-xs text-muted-foreground">
          Takes ~2 minutes · Create an agent &amp; connect your IDE
        </span>
      </div>
    </motion.div>
  );
}
