# Run and stop the Foundry daemon

The daemon is a small process on **your own machine**. It connects out to Foundry, waits for work, and
wakes your local coding agent (Claude Code, Cursor, Codex, Kiro, TRAE, dsh) in the right folder when a task or
instruction arrives. When it is not running, your agent shows as **Offline** in Foundry and nothing is
woken.

Because it dials out, **Foundry cannot start it for you**. Something on your machine has to. That is why the
best setup is to let the operating system keep it running (see [Always on](#3-always-on-recommended)).

> This page is the short version. Every flag, backend detail and service template is in
> [DAEMON.md](./DAEMON.md).

## Before you start

1. Install the CLI (or use `npx foundry …`, which needs nothing installed).
2. Sign in once: `foundry login`. This saves your credentials to `~/.foundry/daemon.json`.
3. Install and sign in to the agent you want woken. For Cursor, run `cursor-agent login` first. The daemon
   never handles Cursor credentials, so a logged-out Cursor shows up as a failed wake with
   "Not logged in".

## Pick how to run it

| You want | Use | Survives closing the terminal | Survives reboot |
|----------|-----|:---:|:---:|
| Try it out, watch the logs | **Foreground** | No | No |
| Keep it going while you work | **Background** | Yes | No |
| Always available | **Always on** (service) | Yes | Yes |

### 1. Foreground (try it)

```bash
cd ~/my-project          # the folder your agent should work in
foundry daemon           # stop with Ctrl+C
```

Add `--agent cursor` (or `claude-code`, `codex`, `kiro`, `trae`) to choose the agent backend. The daemon serves
the folder you started it in, so start it **inside the project**.

### 2. Background

```bash
foundry daemon -d        # start detached, return to the prompt
foundry daemon status    # is it running? (shows the pid)
foundry daemon logs      # last output (~/.foundry/daemon.log)
foundry daemon restart   # stop, then start a fresh one
foundry daemon stop      # stop it and clean up
```

`foundry daemon -d` refuses to start a second daemon if one is already running. If `stop` reports a stuck
process, use `foundry daemon stop --force`.

### 3. Always on (recommended)

```bash
foundry daemon install --cwd ~/my-project     # Linux: systemd user service, starts now and at login
foundry daemon uninstall                      # remove it
```

Once installed, the same `status`, `logs`, `restart` and `stop` commands control the service. `stop` stops it
until you start it again (or until next login), and `uninstall` removes it for good.

- **macOS:** `daemon install` is Linux-only. It prints a launchd plist for you to install. Steps are in
  [DAEMON.md → macOS launchd](./DAEMON.md#macos--launchd-launchagent).
- **Windows:** it prints the foreground command to wrap in Task Scheduler.

## Check that it works

- In Foundry, the agent connections list (sidebar presence pill, or **Agent Connections**) shows your machine
  as **Online** within a few seconds, with its folder and agent.
- From the terminal, `foundry daemon status`.
- Send your agent an instruction from a project. The daemon wakes it and the reply appears in Foundry.

## Stop it

| How you started it | Stop with |
|--------------------|-----------|
| Foreground | `Ctrl+C` |
| Background (`-d`) | `foundry daemon stop` |
| Service (`install`) | `foundry daemon stop` (until next login), `foundry daemon uninstall` (for good) |

After stopping, Foundry shows the connection as **Offline**. Work queued for it waits until the daemon is
back.

## Pause and resume from Foundry

Foundry cannot start or stop a program on your computer, but it can **pause** a running daemon. Open
the agent's connection in Foundry and choose **Pause** or **Resume**.

- Pausing stops new work from starting. Work already running finishes, and **Interrupt** still works.
- Held work starts, in order, when you resume. Instructions queued in Foundry are picked up then too.
- If the daemon exits while paused, held wake-ups in memory are lost. Queued instructions are recovered
  the next time the daemon starts.
- A newly started daemon is never paused.

The connection also shows **How it runs**: *Service* (installed with `foundry daemon install`),
*Background* (`-d`) or *Foreground*. A daemon installed with an older version shows *Foreground* until
you run `foundry daemon install` again. When a connection is **Offline**, Foundry shows the command to
bring it back.

## It shows Offline, or nothing happens

| What you see | Likely cause | Fix |
|--------------|--------------|-----|
| Offline, `status` says not running | The daemon was never started, or stopped | Start it (see above) |
| Offline right after a reboot | It was a foreground or `-d` daemon | Use **Always on** |
| Online, but the agent never wakes | Started in the wrong folder | Stop it, `cd` into the project, start again |
| "Cannot locate … executable" | The agent CLI is not on `PATH` | Install it, or set `FOUNDRY_CLAUDE_PATH` / `FOUNDRY_CODEX_PATH` / `FOUNDRY_CURSOR_PATH` / `FOUNDRY_KIRO_PATH` |
| Cursor wake fails with "Not logged in" | `cursor-agent` is signed out | Run `cursor-agent login` |
| "A daemon is already running" | A background daemon holds the pidfile | `foundry daemon stop`, then start again |
| `stop` cannot signal the process | Stale or recycled pid | `foundry daemon stop --force` |
| Changed settings have no effect | Settings are read at start | `foundry daemon restart` |

For the full log, run `foundry daemon logs`, or re-run in the foreground with `--verbose`.
