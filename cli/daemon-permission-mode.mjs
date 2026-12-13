// cli/daemon-permission-mode.mjs
// Pure resolution of the daemon's permission posture for the woken agent.
// The DEFAULT is now `yolo` (full autonomy) — reversing the prior `foundry`-only
// default. No confirmation needed; the startup banner prominently warns users
// and shows how to opt out with --foundry-only.
//
// This module is PURE: `resolvePermissionMode` does no IO and returns a
// decision object. Zero dependencies — ships in the npm package alongside foundry.mjs.

/**
 * @typedef {"yolo"|"foundry"} PermissionMode
 *   "yolo"   → woken agent gets full autonomy (--dangerously-skip-permissions).
 *   "foundry" → restricted: only mcp__foundry__* tools (no Bash / file edits).
 */

/**
 * @typedef {Object} PermissionDecision
 * @property {PermissionMode} mode        The resolved posture.
 * @property {boolean} needConfirm        True iff the caller must obtain an
 *   interactive TTY y/N confirmation AND persist an ack before starting yolo.
 * @property {boolean} warnUnattended     True iff yolo is starting on a non-TTY
 *   (unattended) — the caller must emit exactly one prominent ⚠ warning line.
 */

/**
 * Resolve the permission posture from the layered inputs. Precedence:
 *   1. Explicit restricted request (`--foundry-only` / FOUNDRY_FOUNDRY_ONLY=1) wins
 *      outright → `foundry`, never needs confirmation.
 *   2. Otherwise the posture is `yolo` (the default; `--yolo` /
 *      FOUNDRY_YOLO=1 select it too, but it is also the no-flag default).
 *      Yolo starts immediately with NO confirmation prompt — the warning banner
 *      tells users how to opt out.
 *
 * `FOUNDRY_YOLO=0`/`"false"` is treated as an explicit opt-OUT of yolo (→
 * `foundry`), symmetric with the `=1`/`"true"` opt-in, so the existing env knob
 * keeps working after the default flip.
 *
 * @param {{ yolo?: boolean, foundryOnly?: boolean }} flags
 * @param {Record<string, string|undefined>} env
 * @param {{ isTTY: boolean, hasAck: boolean }} ctx
 * @returns {PermissionDecision}
 */
export function resolvePermissionMode(flags, env, ctx) {
  const envFoundryOnly = env.FOUNDRY_FOUNDRY_ONLY === "1" || env.FOUNDRY_FOUNDRY_ONLY === "true";
  const envYoloOff = env.FOUNDRY_YOLO === "0" || env.FOUNDRY_YOLO === "false";

  // 1. Explicit restricted request wins — flag, env, or an explicit FOUNDRY_YOLO opt-out.
  if (flags.foundryOnly || envFoundryOnly || envYoloOff) {
    return { mode: "foundry", needConfirm: false, warnUnattended: false };
  }

  // 2. Default + explicit yolo both resolve to yolo with NO confirmation needed.
  // Always warn (both TTY and non-TTY) so users know how to restrict.
  return { mode: "yolo", needConfirm: false, warnUnattended: true };
}

/**
 * The prominent warning shown whenever yolo is active. Names `--foundry-only` as
 * the opt-out switch. Shown in the startup banner for both TTY and non-TTY.
 * @returns {string}
 */
export function yoloWarningLine() {
  return (
    "⚠ PERMISSION MODE: YOLO — the woken agent has FULL autonomy (Bash, file writes, " +
    "any command) under this daemon's API key. Run only in a trusted/sandboxed " +
    "environment. To restrict permissions, use --foundry-only (or FOUNDRY_FOUNDRY_ONLY=1)."
  );
}
