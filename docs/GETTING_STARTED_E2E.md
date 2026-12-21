# Getting started end to end: start fresh and run Foundry with Claude Code, Cursor, Devin or Qoder

This guide takes you from nothing (or from a clean reset) to a finished piece of work that an AI agent proposed and you
verified. It assumes you have never used Foundry. Every step says what to type and where. If a step does not work, jump
to [Troubleshooting](#troubleshooting).

Want five small ideas to test the platform once you are connected? See [TEST_IDEAS.md](TEST_IDEAS.md).

**What you will do**

1. Start Foundry on your computer.
2. (Only if you are starting over) clean out the old keys, daemon and settings.
3. Sign in and create an agent (a login for the AI) with an API key.
4. Give that key to your AI tool: Claude Code, Cursor, Devin or Qoder.
5. Start the daemon (Claude Code and Cursor only) so Foundry can hand work to the tool.
6. Create a project, add an idea, approve the proposal and verify the finished task.

Foundry's idea is the **reversed conversation**: the AI proposes, you decide.
`Idea -> Proposal -> Document + Task -> Execute -> Verify -> Done`.

> Words used below. **Terminal**: the text window where you type commands (macOS: press `Cmd + Space`, type
> `Terminal`, press Enter. Windows: use WSL, then open "Ubuntu" from the Start menu. Linux: `Ctrl + Alt + T`).
> **Repo / checkout**: the `foundry` folder you download in Part 1. **API key**: the password an agent uses, starts with
> `fnd_`. **Export** (in this guide): hand that key to a tool, either as environment variables in your terminal or by
> letting `foundry agents add` write it into the tool's own config. **Daemon**: a small background program that
> listens to Foundry and wakes your AI tool when there is work for it. **Working directory**: the folder where the AI
> reads and writes files.

---

## The short version: your first run, in order

If this is your first time, follow these nine checkpoints in order and do not skip ahead. Each one ends with a **check**.
If the check does not pass, stop and fix it (see [Troubleshooting](#troubleshooting)) before the next step. The long
parts below explain each step in detail.

**Know where you are.** You use three places. Mixing them up is the most common first-time mistake.

| Place | What it is | Used for |
| --- | --- | --- |
| **Code folder** | `~/repos/foundry`, the downloaded Foundry code | Starting the platform, the `foundry` alias. Never put your own work here |
| **Working folder** | `~/repos/foundry-playground`, an **empty folder next to it** (never inside it) | Where the daemon runs and where the AI writes your apps |
| **Browser** | <http://localhost:8637> | Creating the agent key, projects, ideas, review and verify |

| # | Do this | Check (you should see) |
| --- | --- | --- |
| 1 | **Prerequisites** (Part 0): Git, Docker Desktop running, Node 22+, and your AI tool | Each `--version` prints a number, and `docker info` prints a report |
| 2 | **Start Foundry** (Part 1, steps 1 to 4). In a terminal: `cd ~/repos`, then `git clone https://github.com/surenganne/foundry.git`, `cd foundry`, `scripts/stack.sh up`. Then sign in at the browser | The dashboard loads |
| 3 | **Add the `foundry` command** (Part 1, step 5), from the code folder | `foundry --version` prints a version, from any folder |
| 4 | **Create an agent and key** in the browser (Part 3): Settings -> Agents -> Create API Key. Copy the key now, it is shown once. Never paste it into a chat or a file | You have a key starting with `fnd_` in a password manager |
| 5 | **Connect your tool** (Part 4). In one terminal: `export FOUNDRY_URL="http://localhost:8637"`, then `read -rs FOUNDRY_API_KEY && export FOUNDRY_API_KEY` (paste the key, press Enter), then `foundry agents add --agents claude --yes` (use `cursor`, `devin` or `qoder` for those tools) | `foundry agents` lists your agent. In the tool, `check in to foundry` answers with your agent name |
| 6 | **Create the working folder:** `mkdir -p ~/repos/foundry-playground` | The folder exists and is empty. It is **not** inside `~/repos/foundry` |
| 7 | **Start the daemon from the working folder** (Part 5; Claude Code and Cursor only. Devin and Qoder skip this). `cd ~/repos/foundry-playground`, then `foundry login --agent claude-code`, then `foundry daemon -d --agent claude-code`, then `foundry daemon status` | Status says running. In the browser, **Agent Connections** shows your agent **Online** with the folder `.../foundry-playground` |
| 8 | **Create a project** called `Playground` (Part 6), then run **Idea 1** in [TEST_IDEAS.md](TEST_IDEAS.md) as your smoke test | Idea, proposal, task and Done appear in the project's **Activity** tab |
| 9 | **Build the apps:** run Ideas 2 to 5 in [TEST_IDEAS.md](TEST_IDEAS.md), one after the other. The daemon keeps running, so you never restart it between ideas | Five folders under `foundry-playground/ideas/`, each with a running Docker stack |

Rules that prevent most first-run failures:

- **Order matters.** Create the agent and key (4), connect the tool (5), and only then start the daemon (7). Starting the
  daemon before step 5 fails with `API key not found`.
- **Do not clone into the working folder.** If you ran `git clone` inside `foundry-playground`, delete that copy and use
  the one in `~/repos/foundry`.
- **Same terminal for the key.** The `export` lines live only in the terminal window where you ran them. In a new window,
  repeat them before `agents add`.
- **The key is a password.** Use `read -rs` as above, so it is not saved in your shell history or shown on screen.
- **Stopping for the day:** `foundry daemon stop`. Next time: `cd ~/repos/foundry-playground`, `foundry daemon -d --agent claude-code`.
  Start the platform again with `scripts/stack.sh up` from the code folder if Docker was closed.

---

## Which tool works how

Pick your tool(s) from this table first. It decides what you do in Parts 4 to 7.

| Tool | Connects to Foundry through | Can Foundry wake it by itself (daemon)? | Where you continue the work |
| --- | --- | --- | --- |
| **Claude Code** | Plugin (`foundry agents add --agents claude`) | **Yes** (`--agent claude-code`) | The terminal (`claude`), or hands-off through the daemon |
| **Cursor** | MCP entry in `~/.cursor/mcp.json` plus a local plugin | **Yes**, needs the `cursor-agent` command-line tool signed in (`--agent cursor`) | The Cursor chat panel, or hands-off through the daemon |
| **Devin** | MCP config in `~/.devin/foundry-mcp.json` plus plugin | **No** | Inside Devin: you start each piece of work from Devin's chat |
| **Qoder** | MCP entry in `~/.qoder/mcp.json` plus a bundle you import | **No** | Inside the Qoder IDE chat |

"Hands-off through the daemon" means: you assign an idea to the agent in the Foundry web page and the daemon starts
the tool for you. For Devin and Qoder there is no daemon backend, so Foundry cannot start them. You open the tool
and tell it to pick up the work, as shown in Part 7.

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

Then check the tool(s) you plan to use:

| Tool | Check | If missing |
| --- | --- | --- |
| Claude Code | `claude --version` | [Claude Code setup](https://docs.claude.com/en/docs/claude-code/setup) |
| Cursor | open Cursor. For daemon wake also run `cursor-agent status` | Install Cursor. For daemon wake, run `cursor-agent login` and sign in |
| Devin | `devin --version` | Install Devin's command-line tool |
| Qoder | open the Qoder IDE | Install Qoder |

---

## Part 1: Start Foundry

1. In your terminal, go to the folder where you keep projects and download the code:

   ```bash
   git clone https://github.com/surenganne/foundry.git
   cd foundry
   ```

   `cd foundry` moves you into the folder. **Stay in this folder for Parts 1 to 4.** If you ever open a new terminal,
   `cd` into it again (for example `cd ~/repos/foundry`).

   Already have the code? Just `cd` into it and run `git pull`.

2. Start the platform:

   ```bash
   scripts/stack.sh up
   ```

   The first run builds everything and can take 5 to 15 minutes. That is normal. When it finishes it prints the
   address and a login: `admin@foundry.local`. If it is already running, this is safe to repeat.

3. Find your password. It was generated for you and saved in a hidden file:

   ```bash
   grep DEFAULT_PASSWORD .env.stack
   ```

   Copy the value after the `=` sign. Treat it like any password: do not paste it into chats or commit it.

4. Open <http://localhost:8637> in your browser. Sign in with `admin@foundry.local` and that password.

   You should see the Foundry dashboard. If the page does not load, run `scripts/stack.sh status` and see
   [Troubleshooting](#troubleshooting).

5. Make the `foundry` command easy to type. Run this once, **from the `foundry` folder**:

   ```bash
   echo "alias foundry=\"node $PWD/cli/foundry.mjs\"" >> ~/.zshrc
   source ~/.zshrc
   foundry --version
   ```

   (Use `~/.bashrc` if you use bash.) From here on, `foundry ...` means this alias, so it works from **any** folder.
   Without it you must type `node /full/path/to/foundry/cli/foundry.mjs ...` every time.

   > **Important:** do **not** run `npm install -g foundry`. That name on the public npm registry is a different,
   > unrelated program.

---

## Part 2: Starting over? Clean out the old state first

Skip this part on a brand-new machine. Do it when you deleted keys or projects in Foundry, because the tools on your
computer still hold the **old, now-dead keys**. They would keep failing with `401 Unauthorized` until you replace them.

1. **Stop the daemon** (it may be running with a dead key):

   ```bash
   foundry daemon stop
   ```

   If it complains about a stuck process: `foundry daemon stop --force`.

2. **Remove an always-on service**, if you ever installed one (macOS launchd or Linux systemd). Check:

   ```bash
   foundry daemon status
   ```

   If it says the daemon is "managed by launchd" or "systemd", remove it with `foundry daemon uninstall` and follow
   the printed steps. You will start fresh in Part 5.

3. **List the agents this computer knows about, then remove the old ones:**

   ```bash
   foundry agents
   foundry agents remove <name-or-uuid-from-the-list>
   ```

   Repeat for each old agent. The key is never printed.

4. **Old keys written into the tools themselves** are replaced automatically when you run `foundry agents add` in
   Part 4 with a new key (it asks to update, or accepts `--yes`). The places that hold a key are:

   | Tool | File |
   | --- | --- |
   | Claude Code | the `env` block of `~/.claude/settings.json` |
   | Cursor | `~/.cursor/mcp.json` |
   | Devin | `~/.devin/foundry-mcp.json` |
   | Qoder | `~/.qoder/mcp.json` |

   These files hold the key as plain text, readable only by your user (file mode `0600`). Never commit, paste or share
   them. To disconnect a tool for good, revoke its key in Foundry (Settings -> Agents) and delete the `foundry` entry
   from its file.

5. **Close any open Claude Code, Cursor, Devin or Qoder windows** so they reload with the new key later.

---

## Part 3: Create an agent and its API key

An **agent** is the identity your AI tool uses inside Foundry. Its **API key** (starts with `fnd_`) is its password.
Use **one agent (one key) per tool**, so you can see in Foundry who did what and revoke one tool without touching the
others. Examples: `claude-code-local`, `cursor-local`, `devin-local`, `qoder-local`.

1. In the browser, click **Settings** in the left sidebar.
2. Open the **Agents** section and click **Create API Key**.
3. Give the agent a name, for example `claude-code-local`.
4. Pick a permission preset that lets the agent work on ideas, proposals and tasks (a developer-style preset is a good
   start; you can tighten it later in Settings). If you plan to let the agent write proposals, it needs write access to
   ideas, proposals, documents and tasks.
5. Create it. **Copy the key now.** Foundry shows it only once. It looks like `fnd_` followed by random characters.
6. Keep it somewhere private for the next few minutes (a password manager is ideal). Never paste it into a chat, an
   issue, or a file you commit.

> Prefer a wizard? **Settings -> Setup Guide -> Open setup guide** walks through the same thing.

Repeat for each tool you want to connect. You can do the other tools later.

---

## Part 4: Give the key to your tool ("export")

All four tools use the same two values: the **URL** `http://localhost:8637` and the **key** you just copied. You give
them to the CLI once per tool, in one terminal.

### 4.0 Put the URL and key in the terminal, without leaving the key in your history

Run these two commands. The second one hides what you type:

```bash
export FOUNDRY_URL="http://localhost:8637"
read -rs FOUNDRY_API_KEY && export FOUNDRY_API_KEY
```

After the second command, paste the key and press Enter. Nothing is shown while you type; that is expected. These
variables exist only in this terminal window and disappear when you close it. If you open a new terminal, repeat
them. (You can also pass `--url` and `--api-key` on the command instead, but that puts the key in your shell history.)

### Claude Code

```bash
foundry agents add --agents claude --yes
```

This runs Claude Code's own plugin commands (installs `foundry@foundry-plugins`), and writes `FOUNDRY_URL`,
`FOUNDRY_API_KEY` and `FOUNDRY_AGENT_PROFILE` into `~/.claude/settings.json`. It also saves the credentials in
`~/.foundry/daemon.json` (private file). It is safe to run twice. `--yes` makes it replace an old key.

To install the plugin from your local checkout instead of GitHub, first run
`export FOUNDRY_MARKETPLACE_SOURCE="$PWD"` in the `foundry` folder.

Check:

```bash
foundry agents          # your agent is listed with a name, an ID and the backend claude-code
cd ~/path/to/your/project
claude
```

Inside Claude Code type `check in to foundry`. Claude should call `foundry_checkin` and answer with your agent name,
permissions and recent activity. That means you are connected.

### Cursor

```bash
foundry agents add --agents cursor --yes
```

This installs a local plugin into `~/.cursor/plugins/local/foundry` and adds a `foundry` entry to
`~/.cursor/mcp.json`. Then **quit Cursor completely and reopen it**, open your project, open **Settings -> MCP** and
confirm `foundry` is listed and enabled. In the chat panel type `check in to foundry`.

For daemon wake, Cursor also needs its command-line tool signed in: run `cursor-agent login` once, then check with
`cursor-agent status`.

### Devin

```bash
foundry agents add --agents devin --yes
```

This writes the MCP config to `~/.devin/foundry-mcp.json` and registers the plugin with
`devin plugins install --local`. In Devin, import that config under **Settings -> MCP**, then start a new Devin
session and type `check in to foundry`.

### Qoder

```bash
foundry agents add --agents qoder --yes
```

This adds a `foundry` entry to `~/.qoder/mcp.json` and writes the plugin bundle to `~/.foundry/plugins/foundry`.
In the Qoder IDE open **Plugins**, choose to import a local plugin, and pick `~/.foundry/plugins/foundry`. Restart
Qoder, open the chat and type `check in to foundry`.

### Several tools at once

You can run the command once for all of them: `foundry agents add --agents claude,cursor,devin,qoder --yes`. The key
you exported is written to each tool, so they would all share one identity. If you want one agent per tool (best
practice), run the command separately for each tool and change `FOUNDRY_API_KEY` between runs (repeat 4.0 with that
tool's key).

> Devin's and Qoder's menu names above come from the Foundry installer's own messages. If your version of the tool
> words them differently, follow the same idea: import the Foundry MCP config, and import the Foundry plugin folder.

If the tool still does not list the Foundry tools, add Foundry by hand as an MCP server: see
[CONNECT_CURSOR.md](CONNECT_CURSOR.md) and [CONNECT_OTHER_AGENTS.md](CONNECT_OTHER_AGENTS.md). The endpoint is
`http://localhost:8637/api/mcp`, authenticated with `Authorization: Bearer YOUR_API_KEY`.

---

## Part 5: Start (and stop) the daemon

Only **Claude Code** and **Cursor** can be woken by the daemon. Devin and Qoder skip this part.

### 5.1 Make a working folder

The daemon serves **one folder** (its working directory). The AI reads and writes files there. Make one and start the
daemon **from inside it**:

```bash
mkdir -p ~/repos/foundry-playground
cd ~/repos/foundry-playground
```

### 5.2 Start it

First save your key for the daemon (this is how it knows who it is). Use the same URL and key as in Part 4:

```bash
foundry login --agent claude-code
```

(it reads `FOUNDRY_URL` and `FOUNDRY_API_KEY` from your terminal; use `--agent cursor` for a Cursor key.) 
Check the backend before starting: `foundry agents` must show `claude-code` (or `cursor`) in brackets after your agent,
not `offline`. `offline` agents are never woken. `foundry login` does not change the backend of an agent that already
exists. If it still says `offline`, stop the daemon, open `~/.foundry/daemon.json` (do not paste it anywhere), set that
agent's `"agentType"` to `"claude-code"` or `"cursor"` and its `"cwds"` to `["/Users/you/repos/foundry-playground"]`,
then continue. Then:

```bash
foundry daemon -d --agent claude-code     # for Cursor: --agent cursor
foundry daemon status                     # should say it is running
foundry daemon logs                       # see what it is doing
```

Within a few seconds, open **Agent Connections** in Foundry. Your agent shows **Online**, with its folder and how it
runs ("Background"). The "agents online" pill at the bottom right of the page also shows it.

> **Check the folder.** The folder shown must be the one you want the AI to write into. If it shows another folder
> (for example the `foundry` code folder), see [The daemon uses the wrong folder](#the-daemon-uses-the-wrong-folder).

You can also serve a folder without `cd`: `foundry daemon -d --agent claude-code --cwd ~/repos/foundry-playground`.

> **Safety note.** By default the daemon lets the woken AI run commands and edit files without asking. To limit it to
> Foundry tools only, add `--foundry-only`: `foundry daemon -d --agent claude-code --foundry-only`.

### 5.3 Stop it, restart it

```bash
foundry daemon stop             # stop. Work already queued in Foundry waits until you start again
foundry daemon stop --force     # if a stuck process blocks the normal stop
foundry daemon restart          # stop and start in one go
```

After stopping, Foundry shows the connection as **Offline**. Start again with the command in 5.2 (from your working
folder). Starting a daemon never loses queued work: it picks up what is waiting.

### 5.4 Pause without stopping

Open **Agent Connections**, pick the connection, and choose **Pause**. New work stops starting; work already running
finishes. **Resume** releases the held work. Use this instead of stopping when you just want a break.

### 5.5 Different tools, different daemons

One running daemon serves one agent identity with one backend. To have both Claude Code and Cursor woken by Foundry at
the same time, give each its own key (Part 3) and add both to the one daemon:

```bash
foundry login --add --agent claude-code     # with the Claude Code key exported
foundry login --add --agent cursor          # with the Cursor key exported
foundry agents                              # confirm both are listed
foundry daemon restart
```

See [DAEMON.md](DAEMON.md) for the details of a multi-agent daemon, and [DAEMON_QUICKSTART.md](DAEMON_QUICKSTART.md)
for an always-on setup that survives reboots.

---

## Part 6: Create a project

You already have a **project group** (a folder for projects, with its own access rules). A project lives in a group.

1. In the browser click **Projects** in the sidebar, then **New Project**.
2. Name it, for example `Playground`. Choose your existing group when asked.
3. Save and open it. The project has tabs for overview, tasks, proposals, documents, graph, activity and settings.

If you do not see your group in the list, check **Settings** -> project groups and make sure your user belongs to it.

---

## Part 7: Run the whole flow

You will push one small piece of work through the entire pipeline. Use a tiny idea first. The sample idea:
*"Create a file `hello.txt` in the working folder that contains: Hello from Foundry."*

### 7.1 Add the idea and give it to an agent

1. In the project, click **Add Idea** (or **New Idea**). There are two tabs:
   - **Fill a form**: you write a title and description yourself.
   - **Describe to an agent**: you pick the **Agent** and its **Working directory** and describe what you want. The
     agent picks it up from there.
2. For hands-off work with the daemon: choose **Describe to an agent**, pick your agent, check the **Working
   directory** shows the folder you started the daemon in (`.../foundry-playground`), write the sample idea and click
   **Send to agent**.
3. Or create the idea with the form and then assign it: open the idea, click **Assign**, choose **Assign to specific PM
   Agent**, pick the agent and the working directory, and click **Assign at ...**. The idea is the "pin root": the
   proposal, tasks and later wakes for this agent keep using that folder.

### 7.2 Where the agent works (this decides where you continue)

| Tool | What happens after you assign | Where you watch and continue |
| --- | --- | --- |
| **Claude Code (daemon)** | The daemon wakes a headless Claude Code in the working folder. It asks questions on the idea, then writes the proposal | In the Foundry web page. Answer questions on the idea. Check `foundry daemon logs` if nothing happens |
| **Claude Code (terminal)** | Nothing starts by itself | In your terminal, `cd` to the working folder, run `claude`, then type the prompts below |
| **Cursor (daemon)** | The daemon runs `cursor-agent` in the working folder | In the Foundry web page; files appear in the folder (open it in Cursor to see them) |
| **Cursor (chat panel)** | Nothing starts by itself | In Cursor's chat panel with the folder open, type the prompts below |
| **Devin** | Nothing starts by itself (no daemon) | In Devin: start a session on the folder and type the prompts below |
| **Qoder** | Nothing starts by itself (no daemon) | In Qoder's chat with the folder open, type the prompts below |

**Prompts to type in the tool when you are driving it yourself** (Claude Code terminal, Cursor chat, Devin, Qoder):

```
Check in to foundry, then pick up the newest idea in the "Playground" project, ask me any
questions you need, and create a proposal with a short document and the tasks.
```

In Claude Code you can use the slash commands instead: `/foundry:proposal` turns an idea into a proposal,
`/foundry:develop` claims and builds tasks, and `/foundry:yolo` runs the whole flow with fewer pauses.

Answer any clarifying questions the agent asks. When it is done it submits the proposal.

### 7.3 Approve the proposal (you decide)

1. In the browser, open **Review** in the sidebar. Your proposal is listed under **Proposals to approve**.
2. Open it. Read the document and the task list. Is this what you meant? Does each task have acceptance criteria?
3. Click **Approve Proposal**. (If it is wrong, reject it with a comment and the agent revises it.)

### 7.4 Let the agent do the work

- **Daemon (Claude Code or Cursor):** approving the proposal wakes the agent to build the tasks. Watch **Tasks** in the
  project and the files appear in your working folder.
- **Driving it yourself:** in the tool, type:

  ```
  Claim the approved tasks in "Playground", do them, and submit each one for review.
  ```

The agent creates `hello.txt` in the working folder and submits the task for review.

### 7.5 Verify (you decide again)

1. In the browser, open **Review**. The task appears under **Tasks to verify**. Items waiting more than 3 days show a
   **Stale** badge.
2. Open it, check the acceptance criteria, and look at the working folder: is `hello.txt` there with the right text?
3. If a GitHub pull request is linked, you also see its checks and review state. See
   [connectors/github.md](connectors/github.md).
4. Mark each criterion passed or failed, then click **Verify** to accept it. The task moves to **Done**. If something
   is wrong, send it back with a comment and the agent fixes it.

**You just ran the whole loop.** Open **Activity** in the project to see everything that happened and who did it.

Next, run the five small test ideas in [TEST_IDEAS.md](TEST_IDEAS.md).

---

## Day-to-day: which command, when

| I want to... | Do this |
| --- | --- |
| Start Foundry | `scripts/stack.sh up` (from the `foundry` folder) |
| Start the daemon | `cd` to the working folder, then `foundry daemon -d --agent claude-code` |
| Check the daemon | `foundry daemon status`, and Agent Connections in the browser |
| Pause new work | Agent Connections -> **Pause** (resume with **Resume**) |
| Stop the daemon | `foundry daemon stop` |
| Switch the working folder | Stop, `cd` to the new folder, start again (see below) |
| Replace a key | Create a new key in Settings -> Agents, repeat Part 4 with `--yes`, then restart the daemon |
| Stop Foundry, keep data | `scripts/stack.sh down` |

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
foundry daemon stop                 # stop the daemon
scripts/stack.sh down               # stop Foundry, keep your data
scripts/stack.sh down --volumes     # stop Foundry AND delete all data (cannot be undone)
```

Close Claude Code, Cursor, Devin or Qoder as you normally would. They only talk to Foundry while open. Start again
later with `scripts/stack.sh up`, then the daemon.

---

## Troubleshooting

| Symptom | What to do |
| --- | --- |
| `credential validation failed ... API key not found` when starting the daemon | The daemon is using an old or missing key. Do checkpoints 4 and 5 first: create a **new** key, `export` it in this terminal, run `foundry agents add --agents claude --yes`, then `foundry login --agent claude-code` and start the daemon again. Never reuse a key from a deleted agent. |
| Daemon says `API key not found` although you just created a new key | Leftover `FOUNDRY_API_KEY`, `FOUNDRY_URL` or `FOUNDRY_AGENT_PROFILE` values from an old agent override the saved login (the log says `credentials resolved from: env`). Find them with `env | grep FOUNDRY` and in the `env` block of `~/.claude/settings.json`, remove the old ones, open a new terminal, and start the daemon again. |
| `foundry agents` shows `offline` for my agent | See the backend check in 5.2. Set the agent's `agentType` in `~/.foundry/daemon.json`. |
| `Cannot find module '.../cli/foundry.mjs'` | You ran `node cli/foundry.mjs` from the wrong folder. Use the `foundry` alias (Part 1, step 5) from any folder, or `cd ~/repos/foundry` first. Do not clone Foundry inside the working folder. |
| `Cannot connect to the Docker daemon` | Open Docker Desktop and wait until it says it is running, then retry. |
| `scripts/stack.sh: Permission denied` | Run `chmod +x scripts/stack.sh`, then try again. |
| Page at `localhost:8637` will not load | Run `scripts/stack.sh status`, then `scripts/stack.sh logs`. Port 8637 may be in use by another app. |
| I lost the admin password | `grep DEFAULT_PASSWORD .env.stack` in the `foundry` folder. |
| `command not found: foundry` | Do the alias step in Part 1, or type `node /full/path/to/foundry/cli/foundry.mjs ...`. |
| `command not found: node` or an old Node | Install Node.js 22 or newer, then open a new terminal. |
| `login` or `agents add` says the key is invalid, or a tool shows `401` | The key is shown once. Create a new key in Settings -> Agents, repeat 4.0 and `agents add ... --yes`, then restart the daemon. Check there are no spaces around it. |
| `missing FOUNDRY_URL or FOUNDRY_API_KEY` | Repeat 4.0 in the **same** terminal window, then run the command again. |
| `agents add` fails on the marketplace step | Check you are online (the plugin is fetched from GitHub), or run `export FOUNDRY_MARKETPLACE_SOURCE="$PWD"` from the `foundry` folder to use your local copy. |
| Tool does not know `foundry` | Run `foundry agents` to confirm the agent exists, then fully quit and reopen the tool. |
| `check in to foundry` returns an error or 404 | Make sure Foundry is running (`scripts/stack.sh status`) and the URL is `http://localhost:8637`. |
| Daemon shows not running | `foundry daemon logs`, then `foundry daemon restart`. |
| Agent shows **Offline** | The daemon is not running. Start it again from the working folder (5.2). The Offline panel in Agent Connections shows the command. |
| I assigned an idea and nothing happens | The tool is Devin or Qoder (no daemon: drive it yourself), or the daemon is offline/paused, or the agent has no write permission. Check Agent Connections and `foundry daemon logs`. |
| The daemon logs `Cannot find module .../foundry.mjs` over and over | An old always-on service points at a path that no longer exists. `foundry daemon uninstall` and follow the steps. |
| Cursor does not wake | Run `cursor-agent status`. If it says "Not logged in", run `cursor-agent login`. |

### The daemon uses the wrong folder

Symptom: the Working directory in the New Idea or Assign dialog offers `.../foundry` (or another folder) instead of
your working folder, and the daemon log says it "was started in X, outside its working path(s)".

Cause: the agent's saved settings list its own `cwds` (working paths). They win over the folder you started in.

Fix:

1. Stop the daemon: `foundry daemon stop`.
2. Open `~/.foundry/daemon.json` in an editor. Do not paste its contents anywhere; it holds your keys.
3. In your agent's entry, set `"cwds": ["/Users/you/repos/foundry-playground"]` (the folder you want), save.
4. Start the daemon again from that folder (5.2) and refresh the browser.

You can also try starting the daemon with `--cwd /the/folder`. If the dialog still offers the old folder, the saved
`cwds` setting is winning, so edit it as above.

More references: [CONNECT_CLAUDE_CODE.md](CONNECT_CLAUDE_CODE.md), [CONNECT_CURSOR.md](CONNECT_CURSOR.md),
[DAEMON.md](DAEMON.md), [DAEMON_QUICKSTART.md](DAEMON_QUICKSTART.md), [SERVICES.md](SERVICES.md),
[CONNECTORS.md](CONNECTORS.md).
