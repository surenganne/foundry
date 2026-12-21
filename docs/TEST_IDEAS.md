# Five small ideas to test Foundry

Five small web applications, in order, each aimed at a different part of the platform. Two use no database, three use
SQLite. The four apps with code use four stacks: Python FastAPI, Rust, Node.js Express and Go. Every one must ship with Docker, so `docker compose up` starts all of its services. Each takes 15 to 30 minutes. Do them
after you have finished [GETTING_STARTED_E2E.md](GETTING_STARTED_E2E.md): Foundry is running, your agent shows
**Online** in Agent Connections (for Claude Code or Cursor) or is connected in the tool (Devin, Qoder), and you have a
project in your project group.

| # | Idea | Stack | What it tests |
| --- | --- | --- | --- |
| 1 | A hello web page | Static page on nginx, no database | The whole loop, with the smallest possible change |
| 2 | A todo list | nginx web + **Python FastAPI** API + SQLite | A proposal with several tasks, a design document, clarifying questions |
| 3 | A URL shortener | One **Rust** (axum) service + SQLite | Verifying work by actually running it, and failing a criterion |
| 4 | A unit converter, with a rejected proposal | nginx web + **Node.js Express** API, no database | Rejecting and revising a proposal, tasks that depend on each other |
| 5 | An expense tracker split into child ideas | nginx web + **Go** API + SQLite | Breaking a big idea down, Pause and Resume |

## Rules every idea follows

Each idea text below repeats these, so the agent sees them. If a proposal is missing one, reject it.

- **Docker for everything.** The app has a `Dockerfile` per service and a `docker-compose.yml` that starts **all** of its
  services (web, API, anything else). `docker compose up --build` from a clean checkout must work with no other setup.
- **SQLite only, when a database is needed.** No Postgres or MySQL. The database file lives on a named Docker volume so
  data survives `docker compose down` and `up`.
- **One published port per app**, so apps never clash: 8101 to 8105 for ideas 1 to 5.
- **A health check** in the compose file and a short `README.md` with the run command.
- **Small images.** Compiled stacks (Rust, Go) use a multi-stage build so the final image holds only the binary.
- **No secrets in the repo.** Any setting comes from environment variables with safe defaults.

You need Docker Desktop (or Docker Engine with the Compose plugin) running. Check with `docker compose version`.

## Before you start

First time? Complete checkpoints 1 to 7 of [the short version in GETTING_STARTED_E2E.md](GETTING_STARTED_E2E.md#the-short-version-your-first-run-in-order)
(platform running, `foundry` command, agent key, tool connected, working folder, daemon **Online**). The steps below
repeat the parts you need again and assume those are done.

1. **Use a playground folder.** All five apps are built in subfolders of one working folder, so you never restart the
   daemon between ideas. If you followed the guide this is `~/repos/foundry-playground`. Make it if needed:

   ```bash
   mkdir -p ~/repos/foundry-playground
   ```

2. **Start the daemon from it** (Claude Code or Cursor). Skip this for Devin and Qoder:

   ```bash
   cd ~/repos/foundry-playground
   foundry daemon -d --agent claude-code     # for Cursor: --agent cursor
   foundry daemon status
   ```

   In Agent Connections, check the folder shown is `.../foundry-playground`. If it is not, see
   [The daemon uses the wrong folder](GETTING_STARTED_E2E.md#the-daemon-uses-the-wrong-folder).

3. **Create a project** called `Playground` in your existing project group (Projects -> New Project).

4. **Pick how you will drive the agent.** The steps below say "start the agent". That means:

   | Your tool | How to start the agent |
   | --- | --- |
   | Claude Code or Cursor with the daemon | In the idea dialog choose **Describe to an agent**, pick the agent and the `foundry-playground` working directory, paste the idea text, click **Send to agent**. The daemon does the rest |
   | Claude Code in the terminal | `cd ~/repos/foundry-playground`, run `claude`, then type the prompt in the box below |
   | Cursor chat, Devin or Qoder | Open `foundry-playground` in the tool, open its chat, and type the prompt in the box below |

   Prompt to type when you drive the tool yourself:

   ```
   Check in to foundry, pick up the newest idea in the "Playground" project, ask me any questions you need,
   and create a proposal with a short document and the tasks.
   ```

   After you approve a proposal, type:

   ```
   Claim the approved tasks in "Playground", do them, and submit each one for review.
   ```

5. **Every idea follows the same loop:** add the idea, start the agent, answer its questions, review and approve the
   proposal, wait for the tasks to be submitted, verify. The steps below only spell out what is *different* about each.

Keep the project's **Activity** tab open in another browser tab. It shows every step, who did it and when.

---

## Idea 1: A hello web page (smoke test)

**Goal:** prove every piece is connected, including Docker. If this one fails, fix that before the others.

1. In the project click **Add Idea** and use this text:

   > Create a tiny static website in `ideas/01-hello/` that shows the heading `Hello from Foundry`. Serve it with nginx
   > in Docker. Include a `Dockerfile` and a `docker-compose.yml` with a health check, publish it on port 8101, and add
   > a short README with the run command. No database.

2. Start the agent (see Before you start, step 4).
3. The agent should ask few or no questions. If it asks, answer briefly.
4. Open **Review**, open the proposal. Expect one small document and **one or two tasks**.
5. Check a task has acceptance criteria about the page text, the Docker files and the port. Click **Approve Proposal**.
6. Wait for the tasks to move to **Tasks to verify**.
7. Verify it yourself in a terminal:

   ```bash
   cd ~/repos/foundry-playground/ideas/01-hello
   docker compose up --build -d
   curl -s http://localhost:8101 | grep "Hello from Foundry"
   docker compose ps          # expect the service "healthy"
   docker compose down
   ```

8. If it all works, mark the criteria passed and click **Verify**. The tasks move to **Done**.

**You should see:** idea, proposal, one document, a verified task and a closed idea in Activity, and a page served
from a container.

---

## Idea 2: A todo list with an API and SQLite

**Goal:** a normal small feature with a real design document, several tasks and a database.

1. Add the idea:

   > Build a todo list web app in `ideas/02-todo/`. Two services: a `web` service (nginx serving plain HTML, CSS and
   > JavaScript, no frameworks) and an `api` service (**Python 3 with FastAPI**, run with uvicorn) that stores todos in **SQLite** on a named
   > Docker volume. I can add a todo, tick it done, and delete it. Todos must survive a page refresh and a
   > `docker compose down` / `up`. Provide a `Dockerfile` for each service and one `docker-compose.yml` that starts both
   > with health checks. The web page is on port 8102 and talks to the API through the web service (reverse proxy), so
   > the browser only uses one port. Add a README.

2. Start the agent. Expect **clarifying questions** (for example about styling, validation or the API shape). Answer
   them in the idea page (daemon) or in the tool (driving it yourself).
3. In **Review**, open the proposal and read the **document** first, then the tasks. Expect roughly four to six tasks,
   such as API and database, web page, Docker and compose, README. Each should have acceptance criteria you can check.
4. Approve. Watch the tasks run in the Tasks tab (the graph tab shows how they depend on each other).
5. Verify by using it:

   ```bash
   cd ~/repos/foundry-playground/ideas/02-todo
   docker compose up --build -d
   open http://localhost:8102
   ```

   Add two todos, tick one, delete one, refresh the page. Then run `docker compose down` and `docker compose up -d`
   and check the remaining todo is still there. Check each acceptance criterion against what you see.
6. Verify each task and the idea closes when all are done.

**You should see:** a design document in the **Documents** tab, several tasks, a task dependency graph, and a working
app that keeps its data in SQLite across restarts.

---

## Idea 3: A URL shortener you test yourself

**Goal:** verify by running the result, and practice **failing** a criterion so you see the send-back path.

1. Add the idea:

   > Build a URL shortener in `ideas/03-shortener/`: one **Rust** service (use `axum`; `rusqlite` with the `bundled`
   > feature) with **SQLite** on a named Docker volume. Build it with a multi-stage Dockerfile. `POST /shorten` with JSON `{"url": "https://example.com"}` returns a short code. `GET /<code>` redirects
   > to the original URL. An unknown code returns 404 with a clear message, and an invalid URL returns 400. Add a
   > `Dockerfile` and a `docker-compose.yml` with a health check on port 8103, and a README with curl examples.

2. Start the agent, answer questions, review and approve. Make sure there is a criterion for the **unknown code** and
   **invalid URL** cases.
3. When the tasks are ready to verify, test it yourself:

   ```bash
   cd ~/repos/foundry-playground/ideas/03-shortener
   docker compose up --build -d
   curl -s -X POST localhost:8103/shorten -H 'content-type: application/json' -d '{"url":"https://example.com"}'
   curl -si localhost:8103/<code> | head -3     # expect 302 and a Location header
   curl -si localhost:8103/nope | head -1       # expect 404
   curl -si -X POST localhost:8103/shorten -H 'content-type: application/json' -d '{"url":"not a url"}' | head -1   # expect 400
   ```

4. **Try the failure path on purpose.** If everything passes, still mark **one** criterion as failed (for example "also
   reject URLs that are not http or https") and send the task back with a comment: `Please also reject non-http(s)
   URLs and add an example to the README`. The agent should pick the task up again, fix it and resubmit.
5. Verify again and accept.

**You should see:** a task going back and forth, your comment in Activity, and the agent responding to it.

---

## Idea 4: A unit converter, with a rejected proposal

**Goal:** practice saying "no, change this" before any code is written, and see tasks that depend on each other.
This one has two services and no database.

1. Add the idea:

   > Build a unit converter web app in `ideas/04-convert/`. An `api` service (**Node.js with Express**) converts temperature between
   > Celsius and Fahrenheit and length between metres and feet, for example `GET /convert?value=100&from=c&to=f`. A
   > `web` service (nginx with a plain HTML form) calls it. Include automated tests for the API that run with
   > `node --test`. Docker: a `Dockerfile` per service and one `docker-compose.yml` that starts both with health checks,
   > web on port 8104. No database.

2. Start the agent and answer its questions.
3. In **Review**, open the proposal. **Do not approve it yet.** Click **Reject** and write this comment:

   > Please also support Kelvin for temperature, and add a task for a short README with three usage examples.

4. The agent should revise the proposal. Open it again and check that the new proposal has Kelvin and a README task.
   Look at the **graph**: the tests task should depend on the conversion task, the Docker task should depend on both
   services, and the README should come last.
5. Approve, let the tasks run, then verify:

   ```bash
   cd ~/repos/foundry-playground/ideas/04-convert
   (cd api && node --test)
   docker compose up --build -d
   curl -s "localhost:8104/api/convert?value=100&from=c&to=f"    # expect 212
   curl -s "localhost:8104/api/convert?value=0&from=c&to=k"      # expect 273.15
   open http://localhost:8104
   ```

   The exact URL path may differ: use the one in the agent's README.
6. Verify each task.

**You should see:** a rejected proposal with your comment, a revised proposal, tasks that run in dependency order,
passing tests, and a two-service stack that starts with one command.

---

## Idea 5: An expense tracker, split into child ideas, with Pause and Resume

**Goal:** show how Foundry handles an idea that is too big for one proposal, and practice the controls.

1. Create the idea with the agent dialog: **Add Idea -> Describe to an agent**. Tick **Help me break this into child
   ideas**. Use this text:

   > A personal expense tracker web app in `ideas/05-expenses/`. I can record an expense (amount, category, date), see
   > a list, and see a total per category. Three parts: a `web` service (nginx, plain HTML and JavaScript), an `api`
   > service (**Go**, standard library `net/http` and a pure-Go SQLite driver such as `modernc.org/sqlite`, so no cgo) and **SQLite** on a named Docker volume. One `docker-compose.yml` starts everything
   > with health checks, web on port 8105, and `docker compose up --build` must work from a clean checkout. Add a README.

2. Send it. The agent should create a **theme** and **propose child ideas** (for example: database and API, record an
   expense page, list and filter, totals per category, Docker and compose). You confirm them. Remove one you do not
   want and add one of your own if you like.
3. Each child idea gets its own small proposal. Review and approve at least **two** of them.
4. **Try Pause and Resume (daemon only: Claude Code or Cursor).**
   1. While a child idea is being worked on, open **Agent Connections**, pick your connection and click **Pause**.
      You should see a **Paused** badge.
   2. Approve another proposal while paused. Nothing new should start. Running work is allowed to finish.
   3. Click **Resume**. The held work should start in order.
   4. For Devin and Qoder there is no daemon, so there is nothing to pause. Skip this step.
5. Verify the finished tasks by running the stack:

   ```bash
   cd ~/repos/foundry-playground/ideas/05-expenses
   docker compose up --build -d
   open http://localhost:8105
   ```

   Add three expenses in two categories and check the totals. Run `docker compose down` then `up -d` and check the
   expenses are still there.
6. Mark the tasks verified. Notice the parent theme moves forward as its children finish.

**You should see:** a theme with child ideas, several separate proposals, a Paused badge that holds new work, and a
working three-part stack at the end.

---

## What to check at the end

- **Activity** (project) shows each idea's full history, including your reject and send-back comments.
- **Documents** has a design document for the larger ideas.
- **Review** is empty: nothing is waiting on you.
- `~/repos/foundry-playground/ideas/` holds five folders, each with its own `Dockerfile`(s), `docker-compose.yml` and README.
- Clean up the containers and volumes when you are done: run `docker compose down -v` in each of the five folders.
- Agent Connections shows your agent **Online** (stop the daemon with `foundry daemon stop` when you are done).

## Trying other tools

Run Idea 1 and Idea 3 once with each tool you connected, then compare:

| Question | Claude Code | Cursor | Devin | Qoder |
| --- | --- | --- | --- | --- |
| Did the idea start by itself (daemon)? | Yes | Yes, if `cursor-agent` is signed in | No | No |
| Did it ask sensible questions? | | | | |
| Did the proposal have clear acceptance criteria? | | | | |
| Did it pass verification the first time? | | | | |

Fill in your own results. Use a separate Foundry agent (a separate key) for each tool so Activity tells you which tool
did what.

## If something goes wrong

- Nothing starts after you assign an idea: check **Agent Connections** (Online? Paused?) and run
  `foundry daemon logs`. Devin and Qoder never start by themselves.
- `docker compose up` fails with "port is already allocated": a previous idea is still running. Run `docker compose down` there, or `docker ps` to find it.
- The agent writes files in the wrong place: the working directory is wrong. See
  [The daemon uses the wrong folder](GETTING_STARTED_E2E.md#the-daemon-uses-the-wrong-folder).
- More in the [troubleshooting table](GETTING_STARTED_E2E.md#troubleshooting).
