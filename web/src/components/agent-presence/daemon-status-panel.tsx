"use client";

// Daemon run-state block for one connection: how it runs, paused badge,
// offline "bring it back" help, and the Pause/Resume control for online ones.
// Ownership is enforced server-side (403 -> toast); the Agent Connections list
// is already scoped to the viewer's own agents, like the interrupt control.

import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";
import { toast } from "sonner";
import { Loader2, Pause, Play } from "lucide-react";
import { Button } from "@/components/ui/button";
import { authFetch } from "@/lib/auth-client";
import { clientLogger } from "@/lib/logger-client";
import { TONE_BADGE } from "@/lib/status-tone";
import { useAgentPresence } from "@/contexts/agent-presence-context";
import { CommandLine, DAEMON_GUIDE_URL } from "./daemon-connect-cta";
import type { ConnectionView } from "./types";

// clientType -> `foundry daemon --agent` value; unknown types omit the flag.
const AGENT_FLAG: Record<string, string> = {
  claude_code: "claude-code",
  codex: "codex",
  kiro: "kiro",
  dsh: "dsh",
  trae: "trae",
  cursor: "cursor",
};

export function buildRestartCommand(connection: Pick<ConnectionView, "clientType" | "cwd">): string {
  const agent = AGENT_FLAG[connection.clientType];
  const cmd = `foundry daemon -d${agent ? ` --agent ${agent}` : ""}`;
  return connection.cwd ? `cd ${connection.cwd} && ${cmd}` : cmd;
}

const LAUNCH_KEY = {
  service: "launchModeService",
  background: "launchModeBackground",
  foreground: "launchModeForeground",
} as const;

export function DaemonStatusPanel({ connection }: { connection: ConnectionView }) {
  const t = useTranslations("agentConnections");
  const { refreshConnections } = useAgentPresence();
  const online = connection.effectiveStatus === "online";
  const serverPaused = connection.paused === true;
  // Optimistic value until the next poll/SSE refresh brings the server's.
  const [optimistic, setOptimistic] = useState<boolean | null>(null);
  const [pending, setPending] = useState(false);
  useEffect(() => setOptimistic(null), [serverPaused]);
  const paused = optimistic ?? serverPaused;
  const mode = connection.launchMode ? LAUNCH_KEY[connection.launchMode] : undefined;

  const toggle = async () => {
    const next = !paused;
    setPending(true);
    setOptimistic(next);
    try {
      const res = await authFetch("/api/daemon/control", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          command: next ? "pause" : "unpause",
          targetConnectionUuid: connection.uuid,
        }),
      });
      if (!res.ok) {
        setOptimistic(null);
        toast.error(
          res.status === 409
            ? t("controlOffline")
            : res.status === 403
              ? t("controlForbidden")
              : t("controlError"),
        );
        return;
      }
      toast.success(next ? t("pauseSuccess") : t("resumeSuccess"));
      refreshConnections();
    } catch (error) {
      clientLogger.error("Failed to send daemon pause/resume:", error);
      setOptimistic(null);
      toast.error(t("controlError"));
    } finally {
      setPending(false);
    }
  };

  return (
    <div className="flex flex-col gap-3">
      {(mode || paused) && (
        <div className="flex flex-wrap items-center gap-2 text-[13px] text-muted-foreground">
          {mode && <span>{t("runsAs", { mode: t(mode) })}</span>}
          {paused && (
            <span
              className={`rounded-md px-2 py-0.5 text-[12px] font-medium ${TONE_BADGE.warning}`}
            >
              {t("pausedBadge")}
            </span>
          )}
        </div>
      )}
      {online ? (
        <div className="flex flex-col gap-1.5">
          <div>
            <Button variant="outline" size="sm" disabled={pending} onClick={() => void toggle()}>
              {pending ? (
                <Loader2 className="mr-1.5 h-4 w-4 motion-safe:animate-spin" aria-hidden />
              ) : paused ? (
                <Play className="mr-1.5 h-4 w-4" aria-hidden />
              ) : (
                <Pause className="mr-1.5 h-4 w-4" aria-hidden />
              )}
              {paused ? t("resume") : t("pause")}
            </Button>
          </div>
          <p className="text-[12px] leading-relaxed text-muted-foreground">{t("pauseHelp")}</p>
        </div>
      ) : (
        <div className="flex flex-col gap-2 rounded-xl border border-border bg-secondary/50 p-4">
          <p className="text-[13px] text-foreground">{t("offlineHelpTitle")}</p>
          <CommandLine command={buildRestartCommand(connection)} />
          <p className="text-[12px] leading-relaxed text-muted-foreground">{t("offlineHelpWhy")}</p>
          <a
            href={DAEMON_GUIDE_URL}
            target="_blank"
            rel="noopener noreferrer"
            className="text-[12.5px] font-medium text-primary hover:underline"
          >
            {t("offlineHelpGuide")}
          </a>
        </div>
      )}
    </div>
  );
}
