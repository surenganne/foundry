import { Suspense } from "react";
import { getTranslations } from "next-intl/server";
import { Skeleton } from "@/components/ui/skeleton";
import { ProjectPageShell } from "@/components/project-page-shell";
import { requireProjectPageAccess } from "../access-guard";
import { ProjectSettingsProvider } from "./project-settings-context";
import { ProjectSettingsNav } from "./project-settings-nav";

export default async function ProjectSettingsLayout({
  children,
  params,
}: {
  children: React.ReactNode;
  params: Promise<{ uuid: string }>;
}) {
  const { uuid: projectUuid } = await params;
  const { project } = await requireProjectPageAccess(projectUuid);
  const t = await getTranslations("projectSettings");

  return (
    <ProjectPageShell title={<h1>{t("title")}</h1>} description={t("subtitle", { name: project.name })}>
      <ProjectSettingsProvider projectUuid={projectUuid}>
        <div className="flex flex-col gap-4 md:flex-row md:gap-8">
          <ProjectSettingsNav projectUuid={projectUuid} />
          <div className="min-w-0 flex-1">
            <Suspense
              fallback={
                <div className="grid gap-4 lg:grid-cols-2" aria-hidden>
                  <Skeleton className="h-40 w-full" />
                  <Skeleton className="h-40 w-full" />
                </div>
              }
            >
              {children}
            </Suspense>
          </div>
        </div>
      </ProjectSettingsProvider>
    </ProjectPageShell>
  );
}
