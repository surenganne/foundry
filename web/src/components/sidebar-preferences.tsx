"use client";

// src/components/sidebar-preferences.tsx
// Compact appearance control for the sidebar footer.

import { useEffect, useState } from "react";
import { useTheme } from "next-themes";
import { useTranslations } from "next-intl";
import { Monitor, Moon, Sun } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";

type ThemeMode = "light" | "dark" | "system";

export function SidebarPreferences({ mobile = false }: { mobile?: boolean }) {
  const t = useTranslations();
  const { theme, setTheme } = useTheme();
  const [mounted, setMounted] = useState(false);

  useEffect(() => setMounted(true), []);

  const current = (mounted ? theme : undefined) as ThemeMode | undefined;
  const ThemeIcon =
    current === "light" ? Sun : current === "dark" ? Moon : Monitor;
  const themeLabel =
    current === "light"
      ? t("theme.light")
      : current === "dark"
        ? t("theme.dark")
        : t("theme.system");

  const triggerSize = mobile ? "h-8 min-w-8 px-2" : "h-7 min-w-7 px-1.5";
  const iconSize = mobile ? "h-4 w-4" : "h-3.5 w-3.5";

  return (
    <div className="flex items-center gap-1 px-2 pt-0.5">
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button
            variant="ghost"
            size="sm"
            className={`${triggerSize} justify-center gap-1.5 text-muted-foreground hover:text-foreground`}
            aria-label={t("theme.toggleLabel")}
            title={t("theme.toggleLabel")}
          >
            <ThemeIcon className={iconSize} />
            <span className="text-[12px] font-medium" suppressHydrationWarning>
              {mounted ? themeLabel : t("theme.system")}
            </span>
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="start" side="top" className="w-40">
          <DropdownMenuLabel className="text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
            {t("theme.toggleLabel")}
          </DropdownMenuLabel>
          <DropdownMenuRadioGroup
            value={current ?? "system"}
            onValueChange={(v) => setTheme(v as ThemeMode)}
          >
            <DropdownMenuRadioItem value="light">
              <Sun className="mr-2 h-4 w-4" />
              {t("theme.light")}
            </DropdownMenuRadioItem>
            <DropdownMenuRadioItem value="dark">
              <Moon className="mr-2 h-4 w-4" />
              {t("theme.dark")}
            </DropdownMenuRadioItem>
            <DropdownMenuRadioItem value="system">
              <Monitor className="mr-2 h-4 w-4" />
              {t("theme.system")}
            </DropdownMenuRadioItem>
          </DropdownMenuRadioGroup>
        </DropdownMenuContent>
      </DropdownMenu>
    </div>
  );
}
