/**
 * Build in-project deep links for activity feed / cross-entity navigation.
 * Returns null when the target type has no dedicated surface.
 */
export function projectEntityHref(
  projectUuid: string,
  targetType: string,
  targetUuid: string,
): string | null {
  switch (targetType) {
    case "idea":
      return `/projects/${projectUuid}/dashboard?panel=${targetUuid}`;
    case "proposal":
      return `/projects/${projectUuid}/proposals/${targetUuid}`;
    case "task":
      return `/projects/${projectUuid}/tasks/${targetUuid}`;
    case "document":
      return `/projects/${projectUuid}/documents/${targetUuid}`;
    case "project":
      return `/projects/${projectUuid}/dashboard`;
    default:
      return null;
  }
}
