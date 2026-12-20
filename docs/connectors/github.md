# GitHub pull-request links

Not a tracker connector: tasks are not mirrored to GitHub. A task can carry linked pull requests (PRs) as read-only
evidence, shown in the task detail panel ("Pull requests") and as a compact badge in the review queue. A PR event never
changes a task's status. Code: `api/app/integrations/github.py`, `api/app/services/pull_requests.py`,
`api/app/api/pull_requests.py`. Like every connector it is off unless `INTEGRATIONS_ENCRYPTION_KEY` is set.

## Connect
Settings, Connections, GitHub (workspace admin). Paste a **fine-grained personal access token with read-only
Pull requests, Checks and Metadata** permissions on the repositories you want to link. The token is verified with
`GET /user`, stored only as an AES-GCM envelope, never returned or logged. All calls go through `SafeHttp` to
`api.github.com` only. Foundry sends nothing from your tasks to GitHub.

## Linking
* **Automatic**: a webhook PR whose title, description or head branch contains a task UUID (lower-case, canonical, e.g.
  branch `task/<uuid>-fix-login`) links to that task, provided the task belongs to the same company as the connection.
* **Manual**: paste `https://github.com/<owner>/<repo>/pull/<n>` on the task (needs task write access). Anything else
  (http, other hosts, userinfo, ports, extra path) is rejected. A missing PR or a token without access gives a clear error.
* **Refresh** re-reads every linked PR (state, merged, draft, checks from the head commit's check runs), so the feature
  works without webhooks. Max 50 PRs per task.
* Activities `pull_request_linked` and `pull_request_merged` appear in the project activity.

## Webhook (optional, live updates)
Needs `PUBLIC_BASE_URL` reachable over HTTPS. When you connect, Foundry shows once the **payload URL**
(`/api/integrations/github/webhooks/<connectionUuid>`) and a random **secret**. In the GitHub repository or organisation
add a webhook: content type `application/json`, that secret, events **Pull requests**, **Pull request reviews** and **Check suites**. The secret
cannot be shown again; to rotate it delete and re-add the connection. Requests are accepted only with a valid
`X-Hub-Signature-256` (HMAC-SHA256 of the raw body); bodies over 2 MiB are refused; duplicate `X-GitHub-Delivery` ids are
ignored; `ping` is answered; other events return 200 and are ignored. Webhook-provided URLs are never fetched.

## Limits and what is NOT verified
* Check status from webhooks is approximate: with several check suites on one commit a failure stays until Refresh,
  which uses check runs and is authoritative (first 100 runs only).
* `mergeable` is not tracked. Review state is: `approved`, `changes_requested` or `none` (the latest decisive review per
  reviewer counts; a dismissed review clears it; any outstanding change request wins). Webhook review events are
  approximate and `changes_requested` stays until Refresh, which reads `/pulls/{n}/reviews` and is authoritative.
  The review queue shows the worst state across a task's PRs and flags items waiting more than 3 days as **Stale**.
  Forks: `check_suite.pull_requests` is empty for fork PRs, so those only
  update on Refresh or `pull_request` events.
* Deleting the connection keeps existing links but they cannot be refreshed until a new connection is added.
* The payload and response shapes were written from GitHub's documentation and unit-tested with synthetic fixtures; they
  have not been exercised against live GitHub.
