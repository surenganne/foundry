"use client";

import type { ReactNode } from "react";
import { useTranslations } from "next-intl";
import { Lightbulb, FileCheck2, ShieldCheck } from "lucide-react";

const PIPELINE = [
  { key: "frame", icon: Lightbulb },
  { key: "build", icon: FileCheck2 },
  { key: "verify", icon: ShieldCheck },
] as const;

const CAPABILITIES = ["mcp", "keys", "teams"] as const;

function Brand({ className }: { className?: string }) {
  return (
    <div className={className}>
      <img src="/foundry-icon.png" alt="" className="h-9 w-9 rounded-lg" />
      <span className="text-lg font-semibold tracking-tight text-foreground">Foundry</span>
    </div>
  );
}

export function FoundryAuthShell({ children }: { children: ReactNode }) {
  const t = useTranslations("authShell");
  return (
    <div className="flex min-h-screen w-full flex-col bg-background lg:flex-row">
      {/* Obsidian brand panel. `dark` scopes the tokens so it stays obsidian in both themes. */}
      <aside className="dark hidden flex-col justify-between border-r border-border bg-background px-10 py-10 text-foreground lg:flex lg:w-[42%] xl:w-[40%]">
        <Brand className="flex items-center gap-3" />

        <div className="my-auto max-w-md space-y-8 py-10">
          <div className="space-y-3">
            <p className="text-3xl font-semibold leading-tight tracking-tight text-foreground">
              {t("headline")}
            </p>
            <p className="text-sm leading-relaxed text-muted-foreground">{t("subline")}</p>
          </div>

          <ol className="divide-y divide-border border-y border-border">
            {PIPELINE.map(({ key, icon: Icon }) => (
              <li key={key} className="flex items-start gap-3.5 py-4">
                <Icon className="mt-0.5 h-4 w-4 shrink-0 text-primary" aria-hidden="true" />
                <div className="min-w-0">
                  <div className="text-sm font-medium text-foreground">{t(`pipeline.${key}.title`)}</div>
                  <p className="mt-0.5 text-xs leading-relaxed text-muted-foreground">
                    {t(`pipeline.${key}.detail`)}
                  </p>
                </div>
              </li>
            ))}
          </ol>
        </div>

        <p className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">
          {CAPABILITIES.map((k) => (
            <span key={k}>{t(`capabilities.${k}`)}</span>
          ))}
        </p>
      </aside>

      <main className="flex flex-1 flex-col items-center justify-center p-6 sm:p-10">
        <Brand className="mb-8 flex items-center gap-2.5 lg:hidden" />
        {children}
      </main>
    </div>
  );
}
