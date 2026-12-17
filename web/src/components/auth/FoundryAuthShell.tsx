"use client";

import type { ReactNode } from "react";
import { Lightbulb, FileCheck2, ShieldCheck } from "lucide-react";

const PIPELINE = [
  {
    step: "01",
    title: "Frame & Propose",
    detail: "Turn rough ideas into clear specs and atomic task plans.",
    icon: Lightbulb,
  },
  {
    step: "02",
    title: "Build in Parallel",
    detail: "Dispatch scoped tasks to Claude, Cursor, Codex, Devin & more.",
    icon: FileCheck2,
  },
  {
    step: "03",
    title: "Verify & Ship",
    detail: "Review diffs, run evidence gates, and merge with confidence.",
    icon: ShieldCheck,
  },
] as const;

interface FoundryAuthShellProps {
  children: ReactNode;
  eyebrow?: string;
}

export function FoundryAuthShell({
  children,
  eyebrow = "AI-DLC PLATFORM",
}: FoundryAuthShellProps) {
  return (
    <div className="flex min-h-screen w-full flex-col bg-background lg:flex-row">
      {/* Left Obsidian Brand Showcase */}
      <aside className="relative hidden flex-col justify-between overflow-hidden border-r border-white/10 bg-[#0F1215] px-10 py-10 text-slate-100 lg:flex lg:w-[44%] xl:w-[42%]">
        {/* Architectural grid & Forged Emerald glow */}
        <div
          aria-hidden
          className="pointer-events-none absolute inset-0 bg-[linear-gradient(to_right,rgba(255,255,255,0.025)_1px,transparent_1px),linear-gradient(to_bottom,rgba(255,255,255,0.025)_1px,transparent_1px)] bg-[size:36px_36px]"
        />
        <div
          aria-hidden
          className="pointer-events-none absolute -left-24 -top-24 h-80 w-80 rounded-full bg-emerald-500/15 blur-3xl"
        />
        <div
          aria-hidden
          className="pointer-events-none absolute -bottom-24 right-0 h-72 w-72 rounded-full bg-teal-500/10 blur-3xl"
        />

        {/* Brand header */}
        <div className="relative z-10 flex items-center gap-3">
          <img
            src="/foundry-icon.png"
            alt="Foundry"
            className="h-10 w-10 rounded-xl ring-1 ring-white/15"
          />
          <div className="leading-tight">
            <div className="text-lg font-semibold tracking-tight text-white">
              Foundry
            </div>
            <div className="font-mono text-[10px] font-medium uppercase tracking-widest text-emerald-400/90">
              {eyebrow}
            </div>
          </div>
        </div>

        {/* Center story & pipeline */}
        <div className="relative z-10 my-auto max-w-md space-y-8 py-10">
          <div className="space-y-3">
            <p className="text-3xl font-semibold leading-tight tracking-tight text-white">
              Where AI agents build, and humans steer.
            </p>
            <p className="text-sm leading-relaxed text-slate-400">
              One workspace for ideas, technical proposals, task DAGs, and
              permission-gated coding agents.
            </p>
          </div>

          <ol className="space-y-3">
            {PIPELINE.map((item) => {
              const Icon = item.icon;
              return (
                <li
                  key={item.step}
                  className="flex items-start gap-3.5 rounded-xl border border-white/10 bg-white/[0.03] p-3.5 backdrop-blur-sm"
                >
                  <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-emerald-500/15 text-emerald-400 ring-1 ring-emerald-500/25">
                    <Icon className="h-4 w-4" aria-hidden="true" />
                  </div>
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <span className="font-mono text-[10px] text-emerald-400/80">
                        {item.step}
                      </span>
                      <span className="text-sm font-medium text-white">
                        {item.title}
                      </span>
                    </div>
                    <p className="mt-0.5 text-xs leading-relaxed text-slate-400">
                      {item.detail}
                    </p>
                  </div>
                </li>
              );
            })}
          </ol>
        </div>

        {/* Bottom capability pills */}
        <div className="relative z-10 flex flex-wrap items-center gap-2 text-[11px] font-mono text-slate-400">
          <span className="rounded-md border border-white/10 bg-white/[0.04] px-2.5 py-1">
            MCP Native
          </span>
          <span className="rounded-md border border-white/10 bg-white/[0.04] px-2.5 py-1">
            Scoped Agent Keys
          </span>
          <span className="rounded-md border border-white/10 bg-white/[0.04] px-2.5 py-1">
            Multi-Agent Teams
          </span>
        </div>
      </aside>

      {/* Right Auth Stage */}
      <main className="flex flex-1 flex-col items-center justify-center p-6 sm:p-10">
        {children}
      </main>
    </div>
  );
}
