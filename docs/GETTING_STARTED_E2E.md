# Getting started end to end: connect Claude Code (or Cursor) and test Foundry

This guide takes you from nothing to a finished piece of work that an AI agent proposed and you verified. It assumes
you have never used Foundry. Every step says what to type and where. If a step does not work, jump to
[Troubleshooting](#troubleshooting).

**What you will do**

1. Start Foundry on your computer.
2. Sign in and create an agent (a login for the AI) with an API key.
3. Connect Claude Code (or Cursor) to Foundry.
4. Create an idea, let the agent turn it into a proposal, approve it, and verify the finished task.

Foundry's idea is the **reversed conversation**: the AI proposes, you decide.
`Idea -> Proposal -> Document + Task -> Execute -> Verify -> Done`.

> Words used below. **Terminal**: the text window where you type commands (macOS: press `Cmd + Space`, type
> `Terminal`, press Enter. Windows: use WSL, then open "Ubuntu" from the Start menu. Linux: `Ctrl + Alt + T`).
> **Repo / checkout**: the `foundry` folder you download in Part 1. **Daemon**: a small background program that
> listens to Foundry and wakes your AI tool when there is work for it.

---

## Part 0: Check what you need

Open a terminal and run each line. Each should print a version number, not "command not found".

```bash
git --version
docker --version
docker compose version
node --version       # must be v22 or higher
openssl version
```

If something is missing, install it first: [Docker Desktop](https://www.docker.com/products/docker-desktop/) (it
includes Compose), [Node.js 22+](https://nodejs.org/), [Git](https://git-scm.com/downloads).

Make sure **Docker Desktop is open and running**. Check with:

```bash
docker info
```

If it prints a long report you are fine. If it says "Cannot connect to the Docker daemon", start Docker Desktop and
wait a minute.

You also need Claude Code or Cursor installed. For Claude Code, run `claude --version`. If that is "command not
found", follow [Claude Code setup](https://docs.claude.com/en/docs/claude-code/setup) first.

---

## Part 1: Start Foundry

1. In your terminal, go to the folder where you keep projects and download the code:

   ```bash
   git clone https://github.com/surenganne/foundry.git
   cd foundry
   ```

   `cd foundry` moves you into the folder. **Stay in this folder for the rest of the guide.** If you ever open a new
   terminal, `cd` into it again (for example `cd ~/foundry`).

2. Start the platform:

   ```bash
   scripts/stack.sh up
   ```

   The first run builds everything and can take 5 to 15 minutes. That is normal. When it finishes it prints the
   address and a login: `admin@foundry.local`.

3. Find your password. It was generated for you and saved in a hidden file:

   ```bash
   grep DEFAULT_PASSWORD .env.stack
   ```

   Copy the value after the `=` sign. Treat it like any password: do not paste it into chats or commit it.

4. Open <http://localhost:8637> in your browser. Sign in with `admin@foundry.local` and that password.

   You should see the Foundry dashboard. If the page does not load, run `scripts/stack.sh status` and see
   [Troubleshooting](#troubleshooting).

---

## Part 2: Create an agent and its API key

An **agent** is the identity your AI tool uses inside Foundry. Its **API key** (starts with `fnd_`) is its password.

1. In the browser, click **Settings** in the left sidebar.
2. Open the **Agents** section and click **Create API Key**.
3. Give the agent a name, for example `claude-code-local`.
4. Pick a permission preset that lets the agent work on ideas, proposals and tasks (a developer-style preset is a
   good start; you can tighten it later in Settings).
5. Create it. **Copy the key now.** Foundry shows it only once. It looks like `fnd_` followed by random characters.
6. Keep it somewhere private for the next few minutes (a password manager is ideal). Never paste it into a chat, an
   issue, or a file you commit.

> Prefer a wizard? **Settings -> Setup Guide -> Open setup guide** walks through the same thing.

---

## Part 3: Connect your AI tool

Pick **Option A (Claude Code)** or **Option B (Cursor)**. Both use the `foundry` command-line tool inside the repo you
just downloaded.

> **Important:** always run it as `node cli/foundry.mjs ...` from the `foundry` folder. Do **not** run
> `npm install -g foundry`. That name on the public npm registry is a different, unrelated program.

### 3.0 Save your credentials (both options)

In the terminal, in the `foundry` folder:

```bash
node cli/foundry.mjs login --url http://localhost:8637 --api-key YOUR_API_KEY
```

Replace `YOUR_API_KEY` with the `fnd_...` key you copied. Success is a message saying the key was validated and
credentials were saved. They go to `~/.foundry/daemon.json`, a private file only your user can read.

### Option A: Claude Code

1. Install the plugin (it is fetched from GitHub by default):

   ```bash
   node cli/foundry.mjs agents add --agents claude --url http://localhost:8637 --api-key YOUR_API_KEY
   ```

   This runs Claude Code's own plugin commands for you. It is safe to run twice.

   > To install from your local checkout instead of GitHub, first run `export FOUNDRY_MARKETPLACE_SOURCE="$PWD"` in the
   > repo root (the folder that contains `.claude-plugin/marketplace.json`).

2. Check that the agent is registered:

   ```bash
   node cli/foundry.mjs agents
   ```

   You should see your agent listed with a name, an ID and the backend `claude-code`. The key is never printed.

3. Open Claude Code **in your own project folder** (not necessarily the foundry folder):

   ```bash
   cd ~/path/to/your/project
   claude
   ```

4. Inside Claude Code, type this and press Enter:

   ```
   check in to foundry
   ```

   Claude should call `foundry_checkin` and answer with your agent name, its permissions and recent activity. If it
   does, **you are connected.**

### Option B: Cursor

1. Install the Foundry plugin for Cursor:

   ```bash
   node cli/foundry.mjs agents add --agents cursor --url http://localhost:8637 --api-key YOUR_API_KEY
   ```

   This installs a local plugin into `~/.cursor/plugins/local/foundry`.
2. **Quit Cursor completely and reopen it** so it picks up the plugin.
3. Open your project in Cursor and open the chat panel.
4. Type `check in to foundry` and send. Cursor should call the Foundry tools and report your agent identity.

If Cursor does not list the tools, add Foundry by hand as an MCP server: see
[CONNECT_OTHER_AGENTS.md](CONNECT_OTHER_AGENTS.md). The endpoint is `http://localhost:8637/api/mcp`, authenticated
with your `fnd_` key.

---

## Part 4: Start the daemon (so Foundry can wake your AI)

The daemon is optional for a first look, but you need it if you want Foundry to hand work to Claude Code on its own.

```bash
node cli/foundry.mjs daemon -d        # start in the background
node cli/foundry.mjs daemon status    # should say it is running
node cli/foundry.mjs daemon logs      # see what it is doing
```

To stop it at any time:

```bash
node cli/foundry.mjs daemon stop
```

If stop complains about a stuck process, use `node cli/foundry.mjs daemon stop --force`.

By default the daemon serves the folder it was started from. To serve another folder, start it with
`--cwd /path/to/your/project`.

> **Safety note.** By default the daemon lets the woken AI run commands and edit files without asking. To limit it to
> Foundry tools only, start it with `--foundry-only`: `node cli/foundry.mjs daemon -d --foundry-only`.

---

## Part 5: Test the whole flow

You will push one small piece of work through the entire pipeline.

### 5.1 Create a project

1. In the browser, click **Projects** in the sidebar, then **New Project**.
2. Name it `Hello Foundry` and save. Open it.

### 5.2 Add an idea

1. In the project overview click **Add Idea** (or **New Idea**).
2. Write something small and clear, for example:
   *"Add a `hello.txt` file to the project that contains the text: Hello from Foundry."*
3. Click **Submit**.

### 5.3 Let the agent propose

Go back to Claude Code (or Cursor) and type:

```
Check in to foundry, then pick up the newest idea in the "Hello Foundry" project, ask me any
questions you need, and create a proposal with a short document and the tasks.
```

Answer any clarifying questions it asks. When it is done it submits the proposal. (If you started the daemon in Part 4
and assigned the idea to your agent, Foundry can wake the agent for you instead.)

### 5.4 Approve the proposal (you decide)

1. In the browser, open **Review** in the sidebar. Your proposal is listed under **Proposals to approve**.
2. Open it. Read the document and the task list. Is this what you meant?
3. Click **Approve Proposal**. (If it is wrong, reject it with a comment and the agent revises it.)

### 5.5 Let the agent do the work

Back in Claude Code or Cursor:

```
Claim the approved tasks in "Hello Foundry", do them, and submit each one for review.
```

The agent creates `hello.txt` in your project folder and submits the task for review.

### 5.6 Verify (you decide again)

1. In the browser, open **Review**. The task appears under **Tasks to verify**. Items waiting more than 3 days show a
   **Stale** badge.
2. Open it, check the acceptance criteria, and look at your project folder: is `hello.txt` there with the right text?
3. If a GitHub pull request is linked, you also see its checks and review state (for example *Checks passing*,
   *Approved*). See [connectors/github.md](connectors/github.md).
4. Click **Verify** to accept it. The task moves to **Done**.

**You just ran the whole loop.** Open **Activity** in the project to see everything that happened and who did it.

---

## Optional: run Foundry's own automated end-to-end tests

These start a separate throwaway copy of the platform on port 18637, run the checks against it, and remove it. They do
not touch your real data.

```bash
cd e2e
./run.sh up      # build and start the test stack (needs Docker running)
./run.sh test    # run the checks; expect every test to pass
./run.sh down    # stop it and delete its test data
cd ..
```

---

## Stopping everything

```bash
node cli/foundry.mjs daemon stop    # stop the daemon
scripts/stack.sh down               # stop Foundry, keep your data
scripts/stack.sh down --volumes     # stop Foundry AND delete all data (cannot be undone)
```

Start again later with `scripts/stack.sh up`.

---

## Troubleshooting

| Symptom | What to do |
| --- | --- |
| `Cannot connect to the Docker daemon` | Open Docker Desktop and wait until it says it is running, then retry. |
| `scripts/stack.sh: Permission denied` | Run `chmod +x scripts/stack.sh`, then try again. |
| Page at `localhost:8637` will not load | Run `scripts/stack.sh status`, then `scripts/stack.sh logs`. Port 8637 may be in use by another app. |
| I lost the admin password | `grep DEFAULT_PASSWORD .env.stack` in the `foundry` folder. |
| `command not found: node` or an old Node | Install Node.js 22 or newer, then open a new terminal. |
| `login` says the key is invalid | The key is shown once. Create a new key in Settings -> Agents and use that. Check there are no spaces around it. |
| `agents add` fails on the marketplace step | Check you are online (the plugin is fetched from GitHub), or run `export FOUNDRY_MARKETPLACE_SOURCE="$PWD"` from the `foundry` folder to use your local copy. |
| Claude Code does not know `foundry` | Run `node cli/foundry.mjs agents` to confirm the agent exists, then restart `claude`. |
| `check in to foundry` returns an error or 404 | Make sure Foundry is running (`scripts/stack.sh status`) and the URL is `http://localhost:8637`. |
| Daemon shows not running | `node cli/foundry.mjs daemon logs`, then `node cli/foundry.mjs daemon restart`. |

More references: [CONNECT_CLAUDE_CODE.md](CONNECT_CLAUDE_CODE.md), [DAEMON.md](DAEMON.md),
[SERVICES.md](SERVICES.md), [CONNECTORS.md](CONNECTORS.md).
