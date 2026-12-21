# Five small ideas to test Foundry

Five short exercises, in order, each aimed at a different part of the platform. Each takes 10 to 20 minutes. Do them
after you have finished [GETTING_STARTED_E2E.md](GETTING_STARTED_E2E.md): Foundry is running, your agent shows
**Online** in Agent Connections (for Claude Code or Cursor) or is connected in the tool (Devin, Qoder), and you have a
project in your project group.

| # | Idea | What it tests |
| --- | --- | --- |
| 1 | A hello file | The whole loop, with the smallest possible change |
| 2 | A one-page todo list | A proposal with several tasks, a design document, clarifying questions |
| 3 | A word counter you run yourself | Verifying work by actually running it, and failing a criterion |
| 4 | A unit converter, with a rejected proposal | Rejecting and revising a proposal, tasks that depend on each other |
| 5 | An expense tracker split into child ideas | Breaking a big idea down, Pause and Resume |

## Before you start

1. **Use a playground folder.** All five ideas write into subfolders of one working folder, so you never restart the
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

## Idea 1: A hello file (smoke test)

**Goal:** prove every piece is connected. If this one fails, fix that before the others.

1. In the project click **Add Idea** and use this text:

   > Create a file `ideas/01-hello/hello.txt` in the working folder. It must contain exactly one line: `Hello from Foundry`.

2. Start the agent (see Before you start, step 4).
3. The agent should ask few or no questions. If it asks, answer briefly.
4. Open **Review**, open the proposal. Expect one small document and **one task**.
5. Check the task has an acceptance criterion about the file and its text. Click **Approve Proposal**.
6. Wait for the task to move to **Tasks to verify** (or watch it in the project's Tasks tab).
7. Verify it yourself in a terminal:

   ```bash
   cat ~/repos/foundry-playground/ideas/01-hello/hello.txt
   ```

8. If the line is right, mark the criterion passed and click **Verify**. The task moves to **Done**.

**You should see:** idea, proposal, one document, one task, a verified task and a closed idea in Activity.

---

## Idea 2: A one-page todo list

**Goal:** a normal small feature with a real design document and several tasks.

1. Add the idea:

   > Build a single-page todo list in `ideas/02-todo/`. Plain HTML, CSS and JavaScript, no frameworks and no build
   > step. I can add a todo, tick it done, and delete it. Todos must survive a page refresh (use `localStorage`).

2. Start the agent. This time expect **clarifying questions** (for example about styling or keyboard use). Answer them
   in the idea page (daemon) or in the tool (driving it yourself).
3. In **Review**, open the proposal and read the **document** first, then the tasks. Expect roughly three to five
   tasks, such as markup, behaviour, saving, and polish. Each should have acceptance criteria you can check.
4. Approve. Watch the tasks run in the project's Tasks tab (the graph tab shows how they depend on each other).
5. Verify by using it:

   ```bash
   open ~/repos/foundry-playground/ideas/02-todo/index.html
   ```

   Add two todos, tick one, delete one, refresh the page. Check each acceptance criterion against what you see.
6. Verify each task and the idea closes when all are done.

**You should see:** a design document in the project's **Documents** tab, several tasks, a task dependency graph, and a
working page.

---

## Idea 3: A word counter you run yourself

**Goal:** verify by running the result, and practice **failing** a criterion so you see the send-back path.

1. Add the idea:

   > Create a Node script `ideas/03-wordcount/wc.mjs`. Run as `node wc.mjs <file>`, it prints the number of lines,
   > words and characters of the file, like the Unix `wc` command. If the file does not exist it prints a clear error
   > and exits with a non-zero status.

2. Start the agent, answer questions, review and approve. Make sure there is a criterion for the **missing file** case.
3. When the task is ready to verify, test it yourself:

   ```bash
   cd ~/repos/foundry-playground/ideas/03-wordcount
   printf 'one two\nthree\n' > sample.txt
   node wc.mjs sample.txt        # expect 2 lines, 3 words, 15 characters
   node wc.mjs nope.txt          # expect a clear error
   echo "exit status: $?"        # expect non-zero
   ```

4. **Try the failure path on purpose.** If everything passes, still mark **one** criterion as failed (for example "also
   handle an empty file") and send the task back with a comment: `Please also handle an empty file and add an example
   to a README`. The agent should pick the task up again, fix it and resubmit.
5. Verify again and accept.

**You should see:** a task going back and forth, your comment in Activity, and the agent responding to it.

---

## Idea 4: A unit converter, with a rejected proposal

**Goal:** practice saying "no, change this" before any code is written, and see tasks that depend on each other.

1. Add the idea:

   > Build a small command-line unit converter in `ideas/04-convert/`. It converts temperature between Celsius and
   > Fahrenheit and length between metres and feet, for example `node convert.mjs 100 c f`. Include automated tests that
   > run with `node --test`.

2. Start the agent and answer its questions.
3. In **Review**, open the proposal. **Do not approve it yet.** Click **Reject** and write this comment:

   > Please also support Kelvin for temperature, and add a task for a short README with three usage examples.

4. The agent should revise the proposal. Open it again and check that the new proposal has Kelvin and a README task.
   Look at the **graph**: the tests task should depend on the conversion task, the README should come last.
5. Approve, let the tasks run, then verify:

   ```bash
   cd ~/repos/foundry-playground/ideas/04-convert
   node --test
   node convert.mjs 100 c f      # expect 212
   node convert.mjs 0 c k        # expect 273.15
   ```

6. Verify each task.

**You should see:** a rejected proposal with your comment, a revised proposal, tasks that run in dependency order, and
passing tests.

---

## Idea 5: An expense tracker, split into child ideas, with Pause and Resume

**Goal:** show how Foundry handles an idea that is too big for one proposal, and practice the controls.

1. Create the idea with the agent dialog: **Add Idea -> Describe to an agent**. Tick **Help me break this into child
   ideas**. Use this text:

   > A personal expense tracker in `ideas/05-expenses/`. I can record an expense (amount, category, date), see a list,
   > and see a total per category. Plain HTML and JavaScript with `localStorage`.

2. Send it. The agent should create a **theme** and **propose child ideas** (for example: record an expense, list and
   filter, totals per category). You confirm them. Remove one you do not want and add one of your own if you like.
3. Each child idea gets its own small proposal. Review and approve at least **two** of them.
4. **Try Pause and Resume (daemon only: Claude Code or Cursor).**
   1. While a child idea is being worked on, open **Agent Connections**, pick your connection and click **Pause**.
      You should see a **Paused** badge.
   2. Approve another proposal while paused. Nothing new should start. Running work is allowed to finish.
   3. Click **Resume**. The held work should start in order.
   4. For Devin and Qoder there is no daemon, so there is nothing to pause. Skip this step.
5. Verify the finished tasks by opening the page:

   ```bash
   open ~/repos/foundry-playground/ideas/05-expenses/index.html
   ```

   Add three expenses in two categories and check the totals.
6. Mark the tasks verified. Notice the parent theme moves forward as its children finish.

**You should see:** a theme with child ideas, several separate proposals, a Paused badge that holds new work, and a
working page at the end.

---

## What to check at the end

- **Activity** (project) shows each idea's full history, including your reject and send-back comments.
- **Documents** has a design document for the larger ideas.
- **Review** is empty: nothing is waiting on you.
- `~/repos/foundry-playground/ideas/` holds five folders with the real work.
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
- The agent writes files in the wrong place: the working directory is wrong. See
  [The daemon uses the wrong folder](GETTING_STARTED_E2E.md#the-daemon-uses-the-wrong-folder).
- More in the [troubleshooting table](GETTING_STARTED_E2E.md#troubleshooting).
