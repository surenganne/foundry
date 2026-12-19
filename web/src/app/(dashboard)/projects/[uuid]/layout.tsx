// src/app/(dashboard)/projects/[uuid]/layout.tsx
// Server Component — project access gate for every /projects/[uuid]/** page.
// Unauthenticated → /login; no access (missing, other company, private non-member) → 404.
// The sidebar/nav lives in the parent (dashboard) layout; this adds the persistent
// project header + section rail above the page.
//
// It also provides the caller's access level to client components below via
// ProjectAccessProvider (UX only — the server enforces writes). Viewers get a
// read-only hint banner above the page; editors/admins see the page unchanged.

import type { ReactNode } from "react";
import { requireProjectPageAccess } from "./access-guard";
import { ProjectAccessProvider } from "@/contexts/project-access-context";
import { ProjectReadOnlyBanner } from "@/components/project-read-only-banner";
import { ProjectHeader } from "@/components/project-header";

interface ProjectLayoutProps {
  children: ReactNode;
  params: Promise<{ uuid: string }>;
}

export default async function ProjectLayout({ children, params }: ProjectLayoutProps) {
  const { uuid: projectUuid } = await params;
  const { accessLevel, project } = await requireProjectPageAccess(projectUuid);

  // Flex column so full-height pages (kanban/graph/tracker, `fillHeight`) keep
  // filling the space below the header and banner instead of overflowing.
  return (
    <ProjectAccessProvider accessLevel={accessLevel}>
      <div className="flex min-h-0 flex-1 flex-col">
        {accessLevel === "viewer" ? <ProjectReadOnlyBanner /> : null}
        <ProjectHeader
          projectUuid={projectUuid}
          name={project.name}
          visibility={project.visibility}
        />
        <div className="flex min-h-0 flex-1 flex-col">{children}</div>
      </div>
    </ProjectAccessProvider>
  );
}
