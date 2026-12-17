# Dedicated daemon operation rollout

Schema migrations are applied by the API container on start (`python -m app.migrate`, see
[Deploying Foundry](../DEPLOYMENT.md#migrations)). Deploy the server before upgrading CLI clients.
The change adds only a nullable JSONB `operationPayload` column on `DaemonSessionTurn`; existing
triggers and rows remain unchanged.

The default server writes `idea_creation_requested` and `research_requested`.
`operationProtocol=1` on pending-turns returns these triggers and their versioned
payload. Without it (including unknown protocol values), the server projects the
same UUID as `human_instruction` using its saved compatibility prompt.

For turn-advance, `operationProtocol=1` isolates both operations and historical
Research, including when `researchProtocol` is absent. `researchProtocol=1` alone
isolates canonical and historical Research while creation uses ordinary FIFO.
Clients declaring neither retain origin-scoped FIFO/coalesced acknowledgement.

For an emergency rollback, set `FOUNDRY_DEDICATED_OPERATION_WRITES=false` and restart
the server. This switches **new writes only** to historical `human_instruction`;
existing canonical turns remain readable, eligible for admission and confirmable
through all supported client projections. Roll back CLI independently if needed.
Keep a compatible server deployed until canonical pending/running turns have
drained. Do not roll back to a server that cannot read these triggers, remove the
payload column, or rewrite executed history.

Verify rollout using pending reads with no capability, `researchProtocol=1`,
`operationProtocol=1` alone and both flags. Each must retain the same turn UUID,
session and cwd. Invalid canonical payloads return a visible 409 on admission and
remain pending. Repeated running admission is refused; terminal retries retain
existing backend identity and usage semantics.

The backend suite covers these protocols:

```sh
cd backend && uv run pytest -q
```

The end-to-end suite runs the same flows against the docker stack (`e2e/run.sh up`, then `e2e/run.sh test`); it launches no agents.
