"use client";

import { useState, useTransition } from "react";
import { useRouter } from "@/hooks/use-progress-router";
import { useTranslations } from "next-intl";
import { Check } from "lucide-react";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { Textarea } from "@/components/ui/textarea";
import { Label } from "@/components/ui/label";
import { createProposalAction } from "../actions";

interface Idea {
  uuid: string;
  title: string;
  status: string;
  assignee: { uuid: string; name: string } | null;
}

interface CreateProposalFormProps {
  projectUuid: string;
  availableIdeas: Idea[];
  preselectedIdeaUuid?: string;
}

export function CreateProposalForm({
  projectUuid,
  availableIdeas,
  preselectedIdeaUuid,
}: CreateProposalFormProps) {
  const t = useTranslations();
  const router = useRouter();
  const [isPending, startTransition] = useTransition();

  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [selectedIdeaUuids, setSelectedIdeaUuids] = useState<string[]>(
    preselectedIdeaUuid ? [preselectedIdeaUuid] : []
  );
  const [error, setError] = useState<string | null>(null);

  const toggleIdeaSelection = (uuid: string) => {
    setSelectedIdeaUuids((prev) =>
      prev.includes(uuid)
        ? prev.filter((id) => id !== uuid)
        : [...prev, uuid]
    );
  };

  const handleSubmit = () => {
    if (!title.trim()) {
      setError(t("proposals.titleRequired"));
      return;
    }
    if (selectedIdeaUuids.length === 0) {
      setError(t("proposals.selectAtLeastOneIdea"));
      return;
    }

    setError(null);

    startTransition(async () => {
      const result = await createProposalAction(projectUuid, {
        title: title.trim(),
        description: description.trim() || undefined,
        inputType: "idea",
        inputUuids: selectedIdeaUuids,
      });

      if (result.success && result.proposal) {
        router.push(`/projects/${projectUuid}/proposals/${result.proposal.uuid}`);
      } else {
        setError(result.error || t("proposals.createFailed"));
      }
    });
  };

  return (
    <div className="space-y-4">
      <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]">
        {/* Title */}
        <Card className="border-border p-4 md:p-5">
          <h2 className="mb-3 text-sm font-medium text-foreground">{t("proposals.basicInfo")}</h2>
          <div className="space-y-3">
            <div>
              <Label htmlFor="proposal-title" className="mb-1.5 block text-muted-foreground">
                {t("proposals.title")} *
              </Label>
              <Input
                id="proposal-title"
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                placeholder={t("proposals.titlePlaceholder")}
                className="border-border"
              />
            </div>
            <div>
              <Label htmlFor="proposal-description" className="mb-1.5 block text-muted-foreground">
                {t("common.description")}
              </Label>
              <Textarea
                id="proposal-description"
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                placeholder={t("proposals.descriptionPlaceholder")}
                className="min-h-32 resize-y border-border"
              />
            </div>
          </div>
        </Card>

        {/* Source Ideas */}
        <Card className="border-border p-4 md:p-5">
          <h2 className="mb-3 text-sm font-medium text-foreground">
            {t("proposals.selectSourceIdeas")} *
          </h2>
          {availableIdeas.length === 0 ? (
            <p className="text-sm text-muted-foreground">{t("proposals.noAvailableIdeas")}</p>
          ) : (
            <div role="group" aria-label={t("proposals.selectSourceIdeas")} className="space-y-1.5">
              {availableIdeas.map((idea) => {
                const selected = selectedIdeaUuids.includes(idea.uuid);
                return (
                  <button
                    type="button"
                    role="checkbox"
                    aria-checked={selected}
                    key={idea.uuid}
                    onClick={() => toggleIdeaSelection(idea.uuid)}
                    className={`flex min-h-10 w-full items-center justify-between gap-3 rounded-lg border px-3 py-2 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring ${
                      selected ? "border-primary bg-secondary/50" : "border-border hover:border-primary"
                    }`}
                  >
                    <span className="flex min-w-0 items-center gap-3">
                      <span
                        aria-hidden
                        className={`flex h-5 w-5 shrink-0 items-center justify-center rounded border ${
                          selected ? "border-primary bg-primary text-primary-foreground" : "border-border"
                        }`}
                      >
                        {selected && <Check className="h-3 w-3" strokeWidth={3} />}
                      </span>
                      <span className="truncate text-sm font-medium text-foreground">{idea.title}</span>
                    </span>
                    <Badge variant="outline" className="shrink-0 text-xs">
                      {idea.status}
                    </Badge>
                  </button>
                );
              })}
            </div>
          )}
        </Card>
      </div>

      {/* Error Message */}
      {error && (
        <div role="alert" className="rounded-lg bg-destructive/12 p-3 text-sm text-destructive">
          {error}
        </div>
      )}

      {/* Actions */}
      <div className="flex justify-end gap-3">
        <Button variant="outline" onClick={() => router.back()} disabled={isPending}>
          {t("common.cancel")}
        </Button>
        <Button onClick={handleSubmit} disabled={isPending}>
          {isPending ? t("common.creating") : t("proposals.createAndEdit")}
        </Button>
      </div>
    </div>
  );
}
