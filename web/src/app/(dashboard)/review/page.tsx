"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { authFetch } from "@/lib/auth-client";
import { formatDateTime } from "@/lib/format-date";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";

interface QueueItem {
  type: "proposal" | "task";
  uuid: string;
  title: string;
  projectUuid: string;
  projectName: string;
  waitingSince: string;
}
interface Queue {
  proposals: QueueItem[];
  tasks: QueueItem[];
  counts: { proposals: number; tasks: number };
}

const hrefFor = (i: QueueItem) =>
  i.type === "proposal" ? `/projects/${i.projectUuid}/proposals/${i.uuid}` : `/projects/${i.projectUuid}/tasks/${i.uuid}`;

export default function ReviewQueuePage() {
  const t = useTranslations("review");
  const [queue, setQueue] = useState<Queue | null>(null);
  const [failed, setFailed] = useState(false);

  const load = useCallback(async () => {
    setFailed(false);
    try {
      const res = await authFetch("/api/review-queue", { cache: "no-store" });
      const body = await res.json();
      if (!res.ok || !body.success) throw new Error("failed");
      setQueue(body.data as Queue);
    } catch {
      setFailed(true);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const section = (title: string, items: QueueItem[], total: number, empty: string) => (
    <section className="mb-8">
      <h2 className="mb-2 text-sm font-semibold text-foreground">
        {title} <span className="text-muted-foreground">({total})</span>
      </h2>
      {items.length === 0 ? (
        <p className="text-[13px] text-muted-foreground">{empty}</p>
      ) : (
        <div className="flex flex-col gap-2">
          {items.map((i) => (
            <Link key={i.uuid} href={hrefFor(i)}>
              <Card className="px-4 py-3 transition-colors hover:bg-secondary">
                <div className="text-sm font-medium text-foreground">{i.title}</div>
                <div className="text-[12px] text-muted-foreground">
                  {i.projectName} · {t("waiting", { when: formatDateTime(i.waitingSince) })}
                </div>
              </Card>
            </Link>
          ))}
          {total > items.length && (
            <p className="text-[12px] text-muted-foreground">{t("showing", { shown: items.length, total })}</p>
          )}
        </div>
      )}
    </section>
  );

  return (
    <div className="mx-auto w-full max-w-3xl p-4 sm:p-6">
      <h1 className="text-xl font-semibold text-foreground">{t("title")}</h1>
      <p className="mb-6 mt-1 text-[13px] text-muted-foreground">{t("subtitle")}</p>
      {failed ? (
        <div className="flex items-center gap-3 text-[13px] text-destructive">
          {t("error")}
          <Button variant="outline" size="sm" onClick={() => void load()}>
            {t("retry")}
          </Button>
        </div>
      ) : queue ? (
        <>
          {section(t("proposals"), queue.proposals, queue.counts.proposals, t("emptyProposals"))}
          {section(t("tasks"), queue.tasks, queue.counts.tasks, t("emptyTasks"))}
        </>
      ) : null}
    </div>
  );
}
