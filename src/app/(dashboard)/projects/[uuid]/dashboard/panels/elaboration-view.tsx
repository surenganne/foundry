"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";
import { Bot, Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Separator } from "@/components/ui/separator";
import { ElaborationPanel } from "@/components/elaboration-panel";
import { MarkdownContent } from "@/components/markdown-content";
import { motion } from "framer-motion";
import { fadeIn } from "@/lib/animation";
import type { IdeaResponse } from "@/types/api";
import type { ElaborationResponse } from "@/types/elaboration";
import { AssigneeSection } from "./assignee-section";
import { useAgentPresenceOptional } from "@/contexts/agent-presence-context";
import { assigneeOwningAgentUuid } from "@/lib/start-development";

interface ElaborationViewProps {
  idea: IdeaResponse;
  // Elaboration data is loaded once at the panel level and shared with the
  // footer's "Verify Elaborate" gate — no separate fetch here.
  elaboration: ElaborationResponse | null;
  isLoading: boolean;
  onRefresh: () => Promise<void> | void;
  // Reassign entry: the panel wires these so the assignee block below becomes
  // the reassign trigger (replaces the removed footer reassign button).
  onReassign?: () => void;
  canReassign?: boolean;
  // Skip-elaboration entry: shown only when the panel says the current user can
  // skip (elaborating, not resolved, assigned to them). The panel owns the server call.
  canSkipElaboration?: boolean;
  onSkipElaboration?: (reason: string) => Promise<{ success: boolean; error?: string }>;
}

export function ElaborationView({
  idea,
  elaboration,
  isLoading,
  onRefresh,
  onReassign,
  canReassign,
  canSkipElaboration,
  onSkipElaboration,
}: ElaborationViewProps) {
  const t = useTranslations("ideaTracker");
  const tCommon = useTranslations("common");
  // Presence is optional (absent in isolated renders): only warn when we know the live connections.
  const presence = useAgentPresenceOptional();
  const owningAgentUuid = assigneeOwningAgentUuid(idea.assignee);
  const agentOffline =
    presence !== null &&
    presence !== undefined &&
    owningAgentUuid !== null &&
    !presence.connections.some((c) => c.agentUuid === owningAgentUuid && c.effectiveStatus === "online");

  if (isLoading) {
    return (
      <div className="flex items-center justify-center py-12">
        <Loader2 className="h-5 w-5 animate-spin text-primary" />
      </div>
    );
  }

  return (
    <motion.div variants={fadeIn} initial="initial" animate="animate">
      {/* Assignee Section — doubles as the reassign trigger (elaboration q2). */}
      <AssigneeSection
        assignee={idea.assignee}
        onReassign={onReassign}
        editable={canReassign}
      />

      <Separator className="my-5 bg-secondary" />

      {/* Elaboration Q&A Panel — primary content, right after assignee */}
      {elaboration && elaboration.rounds.length > 0 ? (
        <div>
          <ElaborationPanel
            ideaUuid={idea.uuid}
            elaboration={elaboration}
            onRefresh={onRefresh}
          />
        </div>
      ) : idea.status === "open" ? (
        /* Open idea — prompt to assign */
        <div className="flex flex-col items-center justify-center gap-3 py-8 text-center">
          <div className="flex h-10 w-10 items-center justify-center rounded-full bg-[#FFF3E0] dark:bg-[#3a2a12]">
            <Bot className="h-5 w-5 text-[#E65100] dark:text-[#F0A050]" />
          </div>
          <div>
            <p className="text-sm font-medium text-foreground">
              {t("panel.elaborationNotStarted")}
            </p>
            <p className="mt-1 text-xs text-muted-foreground">
              {t("panel.elaborationNotStartedDesc")}
            </p>
          </div>
        </div>
      ) : (
        /* Elaborating but no rounds yet — agent working */
        <div className="flex flex-col items-center justify-center gap-3 py-8 text-center">
          <div className="flex h-10 w-10 items-center justify-center rounded-full bg-[#E3F2FD] dark:bg-[#13253a]">
            <Bot className="h-5 w-5 text-[#1976D2] dark:text-[#5AA9F0]" />
          </div>
          <div>
            <p className="text-sm font-medium text-foreground">
              {t("panel.elaborationWaiting")}
            </p>
            <p className="mt-1 text-xs text-muted-foreground">
              {t("panel.elaborationWaitingDesc")}
            </p>
            {agentOffline && (
              <div
                role="alert"
                data-testid="agent-offline-warning"
                className="mx-auto mt-3 max-w-sm rounded-md border border-amber-300 bg-amber-50 px-3 py-2 text-left text-xs text-amber-900 dark:border-amber-700 dark:bg-amber-950/40 dark:text-amber-200"
              >
                <p className="font-medium">{t("panel.agentOfflineTitle")}</p>
                <p className="mt-1">{t("panel.agentOfflineDesc")}</p>
              </div>
            )}
          </div>
        </div>
      )}

      {canSkipElaboration && onSkipElaboration && (
        <>
          <Separator className="my-5 bg-secondary" />
          <SkipElaborationForm onSkip={onSkipElaboration} onDone={onRefresh} />
        </>
      )}

      {/* Content Section */}
      {idea.content && (
        <>
          <Separator className="my-5 bg-secondary" />
          <div>
            <Label className="text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
              {tCommon("content")}
            </Label>
            <div className="mt-2">
              <div className="prose prose-sm max-w-none text-[13px] leading-relaxed text-foreground">
                <MarkdownContent>{idea.content}</MarkdownContent>
              </div>
            </div>
          </div>
        </>
      )}
    </motion.div>
  );
}

interface SkipElaborationFormProps {
  onSkip: (reason: string) => Promise<{ success: boolean; error?: string }>;
  onDone: () => Promise<void> | void;
}

// Collapsed by default so the panel stays calm; expands into a reason field
// (the server requires one) and confirms before marking requirements resolved.
function SkipElaborationForm({ onSkip, onDone }: SkipElaborationFormProps) {
  const t = useTranslations("elaboration");
  const tCommon = useTranslations("common");
  const [isOpen, setIsOpen] = useState(false);
  const [reason, setReason] = useState("");
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const close = () => {
    setIsOpen(false);
    setReason("");
    setError(null);
  };

  const handleConfirm = async () => {
    const trimmed = reason.trim();
    if (!trimmed) {
      setError(t("skipReasonRequired"));
      return;
    }
    setIsSubmitting(true);
    setError(null);
    const result = await onSkip(trimmed);
    setIsSubmitting(false);
    if (result.success) {
      close();
      await onDone();
    } else {
      setError(result.error || t("skipFailed"));
    }
  };

  return (
    <div className="rounded-lg border border-border bg-background p-3">
      {!isOpen ? (
        <div className="flex items-center justify-between gap-3">
          <p className="text-xs text-muted-foreground">{t("skipConfirmDescription")}</p>
          <Button
            variant="outline"
            size="sm"
            className="shrink-0 border-border"
            onClick={() => setIsOpen(true)}
          >
            {t("skipButton")}
          </Button>
        </div>
      ) : (
        <div className="space-y-2">
          <Label htmlFor="skip-elaboration-reason" className="text-[13px] font-medium text-foreground">
            {t("skipConfirmTitle")}
          </Label>
          <p className="text-xs text-muted-foreground">{t("skipConfirmDescription")}</p>
          <Label htmlFor="skip-elaboration-reason" className="text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
            {t("skipReasonLabel")}
          </Label>
          <Input
            id="skip-elaboration-reason"
            value={reason}
            onChange={(e) => {
              setReason(e.target.value);
              if (error) setError(null);
            }}
            placeholder={t("skipReasonPlaceholder")}
            className="border-border text-sm focus-visible:ring-primary"
            autoFocus
          />
          {error && <p className="text-xs text-destructive">{error}</p>}
          <div className="flex justify-end gap-2 pt-1">
            <Button
              variant="outline"
              size="sm"
              className="border-border"
              onClick={close}
              disabled={isSubmitting}
            >
              {tCommon("cancel")}
            </Button>
            <Button
              size="sm"
              className="bg-primary hover:bg-primary/90 text-primary-foreground"
              onClick={handleConfirm}
              disabled={isSubmitting || !reason.trim()}
            >
              {isSubmitting ? tCommon("processing") : t("skipButton")}
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}
