"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";
import { ChevronDown, ChevronRight } from "lucide-react";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import { PresenceIndicator } from "@/components/ui/presence-indicator";
import { IdeaCard, type IdeaCardItem } from "./idea-card";

interface IdeaStatusGroupProps {
  status: string;
  ideas: IdeaCardItem[];
  defaultOpen?: boolean;
  onIdeaClick?: (uuid: string) => void;
}

const statusDotClass: Record<string, string> = {
  human_conduct_required: "bg-primary",
  in_progress: "bg-primary/70",
  todo: "border-2 border-muted-foreground/50 bg-transparent",
  done: "bg-primary",
};

const statusI18nKeys: Record<string, string> = {
  todo: "todo",
  in_progress: "inProgress",
  human_conduct_required: "humanConductRequired",
  done: "done",
};

export function IdeaStatusGroup({
  status,
  ideas,
  defaultOpen = true,
  onIdeaClick,
}: IdeaStatusGroupProps) {
  const t = useTranslations("ideaTracker");
  const hasIdeas = ideas.length > 0;
  const [isOpen, setIsOpen] = useState(hasIdeas ? defaultOpen : false);

  const statusKey = statusI18nKeys[status] || "todo";
  const dotClass = statusDotClass[status] || statusDotClass.todo;

  return (
    <Collapsible
      open={isOpen}
      onOpenChange={setIsOpen}
      className="overflow-hidden rounded-lg border border-border bg-card"
    >
      <CollapsibleTrigger className="group flex w-full cursor-pointer items-center gap-2 px-3 py-2 text-left hover:bg-secondary/50">
        {isOpen ? (
          <ChevronDown className="h-3.5 w-3.5 shrink-0 text-muted-foreground transition-colors group-hover:text-foreground" />
        ) : (
          <ChevronRight className="h-3.5 w-3.5 shrink-0 text-muted-foreground transition-colors group-hover:text-foreground" />
        )}
        <span className={`h-2 w-2 shrink-0 rounded-full ${dotClass}`} aria-hidden="true" />
        <span className={`text-sm font-medium transition-colors group-hover:text-foreground ${hasIdeas ? "text-foreground" : "text-muted-foreground"}`}>
          {t(`status.${statusKey}`)}
        </span>
        <span className="rounded-md bg-secondary px-1.5 py-0.5 text-xs tabular-nums text-muted-foreground">
          {ideas.length}
        </span>
      </CollapsibleTrigger>

      {hasIdeas && (
        <CollapsibleContent>
          <div className="border-t border-border">
            {ideas.map((idea, idx) => (
              <div key={idea.uuid}>
                {idx > 0 && (
                  <div className="mx-0 h-px bg-border" />
                )}
                <PresenceIndicator entityType="idea" entityUuid={idea.uuid} badgeInside>
                  <IdeaCard idea={idea} onClick={onIdeaClick} />
                </PresenceIndicator>
              </div>
            ))}
          </div>
        </CollapsibleContent>
      )}
    </Collapsible>
  );
}
