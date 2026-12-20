import { Suspense } from "react";
import { getTranslations } from "next-intl/server";
import { SettingsNav } from "./settings-nav";

export default async function SettingsLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  const t = await getTranslations("settings");

  return (
    <div className="min-h-full bg-background">
      <div className="mx-auto w-full max-w-[1680px] px-4 py-4 md:px-6 lg:px-8">
        <header className="flex min-h-9 items-baseline gap-3">
          <h1 className="shrink-0 text-xl font-semibold tracking-tight text-foreground">
            {t("title")}
          </h1>
          <p className="hidden min-w-0 truncate text-sm text-muted-foreground md:block">
            {t("subtitle")}
          </p>
        </header>

        <div className="mt-3 flex flex-col gap-4 lg:flex-row lg:gap-8">
          <Suspense
            fallback={
              <div
                className="h-40 w-full animate-pulse rounded-lg bg-secondary lg:w-48"
                aria-hidden
              />
            }
          >
            <SettingsNav />
          </Suspense>
          <div className="min-w-0 flex-1">
            <Suspense
              fallback={
                <div
                  className="h-48 animate-pulse rounded-lg bg-secondary"
                  role="status"
                  aria-label={t("title")}
                />
              }
            >
              {children}
            </Suspense>
          </div>
        </div>
      </div>
    </div>
  );
}
