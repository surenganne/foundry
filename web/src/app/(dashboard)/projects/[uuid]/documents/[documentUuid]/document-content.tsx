"use client";

import { useState, useTransition } from "react";
import { useRouter } from "@/hooks/use-progress-router";
import { useTranslations } from "next-intl";
import { MarkdownContent } from "@/components/markdown-content";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { updateDocumentAction } from "./actions";
import { Pencil } from "lucide-react";
import { useCanEditProject } from "@/contexts/project-access-context";

interface DocumentContentProps {
  documentUuid: string;
  projectUuid: string;
  initialContent: string;
}

export function DocumentContent({ documentUuid, projectUuid, initialContent }: DocumentContentProps) {
  const t = useTranslations();
  const canEdit = useCanEditProject();
  const router = useRouter();
  const [isEditing, setIsEditing] = useState(false);
  const [editContent, setEditContent] = useState(initialContent);
  const [isPending, startTransition] = useTransition();

  const handleSave = () => {
    startTransition(async () => {
      const result = await updateDocumentAction(documentUuid, projectUuid, editContent);
      if (result.success) {
        setIsEditing(false);
        router.refresh();
      }
    });
  };

  const handleCancel = () => {
    setEditContent(initialContent);
    setIsEditing(false);
  };

  return (
    <Card className="min-w-0 border-border p-4 md:p-6">
      <div className="mb-3 flex items-center justify-between">
        <h2 className="text-sm font-medium text-foreground">{t("common.content")}</h2>
        {isEditing ? (
          <div className="flex gap-2">
            <Button variant="outline" onClick={handleCancel} disabled={isPending}>
              {t("common.cancel")}
            </Button>
            <Button onClick={handleSave} disabled={isPending}>
              {isPending ? t("common.processing") : t("documents.saveChanges")}
            </Button>
          </div>
        ) : canEdit && (
          <Button variant="outline" onClick={() => setIsEditing(true)}>
            <Pencil className="mr-2 h-4 w-4" aria-hidden />
            {t("common.edit")}
          </Button>
        )}
      </div>

      {isEditing ? (
        <textarea
          value={editContent}
          onChange={(e) => setEditContent(e.target.value)}
          className="mobile-input-text min-h-[60vh] w-full resize-y rounded-lg border border-border bg-background p-4 font-mono text-sm focus-visible:border-primary focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-primary"
          placeholder={t("documents.documentContent")}
        />
      ) : (
        <div className="prose prose-sm max-w-[75ch] text-foreground">
          {initialContent ? (
            <MarkdownContent>{initialContent}</MarkdownContent>
          ) : (
            <span className="text-muted-foreground italic">{t("common.noContent")}</span>
          )}
        </div>
      )}
    </Card>
  );
}
