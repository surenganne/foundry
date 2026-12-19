import Link from "next/link";
import { cn } from "@/lib/utils";

/**
 * Shared Operate chrome for project routes — mirrors Settings layout:
 * compact one-row header (title, inline description, actions), fluid width.
 */
export function ProjectPageShell({
  title,
  description,
  actions,
  children,
  className,
  contentClassName,
  fillHeight = false,
}: {
  title: React.ReactNode;
  description?: React.ReactNode;
  actions?: React.ReactNode;
  children: React.ReactNode;
  className?: string;
  contentClassName?: string;
  /** Use for full-height panes (kanban, graph, tracker). */
  fillHeight?: boolean;
}) {
  return (
    <div
      className={cn(
        "min-h-full bg-background",
        fillHeight && "flex min-h-0 flex-1 flex-col",
        className,
      )}
    >
      <div
        className={cn(
          "mx-auto w-full max-w-[1680px] px-4 py-4 md:px-6 lg:px-8",
          fillHeight && "flex min-h-0 flex-1 flex-col",
        )}
      >
        <header className="flex min-h-9 flex-wrap items-center justify-between gap-x-4 gap-y-2">
          <div className="flex min-w-0 flex-1 items-baseline gap-3">
            <div className="shrink-0 text-lg font-semibold text-foreground [&_h1]:text-lg [&_h1]:font-semibold">
              {title}
            </div>
            {description ? (
              <div className="hidden min-w-0 flex-1 truncate text-sm text-muted-foreground md:block">
                {description}
              </div>
            ) : null}
          </div>
          {actions ? (
            <div className="flex shrink-0 flex-wrap items-center justify-end gap-2">
              {actions}
            </div>
          ) : null}
        </header>
        <div
          className={cn(
            "mt-3",
            fillHeight && "flex min-h-0 flex-1 flex-col",
            contentClassName,
          )}
        >
          {children}
        </div>
      </div>
    </div>
  );
}

/** Horizontal section chips — same active language as SettingsNav. */
export function ProjectSectionRail({
  children,
  className,
  "aria-label": ariaLabel,
}: {
  children: React.ReactNode;
  className?: string;
  "aria-label"?: string;
}) {
  return (
    <nav
      aria-label={ariaLabel}
      className={cn(
        "mb-3 flex gap-1 overflow-x-auto border-b border-border pb-2",
        className,
      )}
    >
      {children}
    </nav>
  );
}

export function ProjectSectionLink({
  href,
  active,
  children,
  className,
}: {
  href: string;
  active?: boolean;
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <Link
      href={href}
      aria-current={active ? "page" : undefined}
      className={cn(
        "inline-flex shrink-0 items-center gap-1.5 rounded-md px-3 py-1.5 text-sm transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
        active
          ? "bg-primary/10 font-medium text-primary"
          : "text-muted-foreground hover:bg-secondary hover:text-foreground",
        className,
      )}
    >
      {children}
    </Link>
  );
}
