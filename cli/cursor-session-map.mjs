// cli/cursor-session-map.mjs
// Daemon-local persistence of the Cursor Agent `anchor → chatId` map. cursor-agent
// GENERATES its own chat id (reported as `session_id` on every stream-json frame),
// so the daemon records it keyed by the Foundry session anchor and passes it back
// with `cursor-agent --resume <chatId>` on the next wake for that anchor.
// Store: ~/.foundry/cursor-sessions.json (see session-map.mjs for the contract).

import { createSessionMap } from "./session-map.mjs";

const map = createSessionMap({ filename: "cursor-sessions.json", logPrefix: "cursor-session-map" });

/** Absolute path to the Cursor chat-id map, alongside ~/.foundry/daemon.json. */
export function cursorSessionMapPath() {
  return map.mapPath();
}

/** The chat id recorded for `anchor`, or null. Never throws. */
export function getSessionId(anchor, deps = {}) {
  return map.get(anchor, deps);
}

/** Record `anchor → chatId` (atomic, best-effort, never throws). */
export function setSessionId(anchor, sessionId, deps = {}) {
  map.set(anchor, sessionId, deps);
}

/** Every `anchor → chatId` entry. Never throws. */
export function getAllSessionIds(deps = {}) {
  return map.entries(deps);
}

/** Delete `anchor` only while it still maps to `expectedSessionId`. Never throws. */
export function removeSessionId(anchor, expectedSessionId, deps = {}) {
  map.remove(anchor, expectedSessionId, deps);
}

export const cursorSessionMap = map;
