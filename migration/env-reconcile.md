# Env var reconciliation (generated)

| var | read in code (files) | .env.example | docs | deploy files |
|---|---|---|---|---|
| `AUTH_TRUST_PROXY` | 1 | yes | yes | yes |
| `AUTH_TRUST_PROXY_HOPS` | 1 | yes | yes | yes |
| `COOKIE_SECURE` | 1 | yes | yes | yes |
| `DATABASE_URL` | 4 | yes | yes | yes |
| `DB_HOST` | 1 | **no** | yes | yes |
| `DB_NAME` | 1 | **no** | yes | yes |
| `DB_PASSWORD` | 1 | **no** | yes | yes |
| `DB_PORT` | 1 | **no** | yes | yes |
| `DB_USERNAME` | 1 | **no** | yes | yes |
| `DEFAULT_PASSWORD` | 1 | yes | yes | yes |
| `DEFAULT_USER` | 1 | yes | yes | yes |
| `FOUNDRY_API_KEY` | 1 | **no** | yes | no |
| `FOUNDRY_CLAUDE_SETTINGS_PATH` | 1 | **no** | yes | no |
| `FOUNDRY_DAEMON_CONFIG_PATH` | 1 | **no** | yes | no |
| `FOUNDRY_DEDICATED_OPERATION_WRITES` | 1 | **no** | yes | no |
| `FOUNDRY_USE_PGLITE` | 1 | **no** | yes | no |
| `LOG_LEVEL` | 1 | **no** | yes | no |
| `NEXTAUTH_SECRET` | 4 | yes | yes | yes |
| `NEXTAUTH_URL` | 3 | yes | yes | yes |
| `NEXT_PUBLIC_LOG_LEVEL` | 1 | **no** | yes | no |
| `NEXT_RUNTIME` | 1 | **no** | **no** | no |
| `NODE_ENV` | 6 | **no** | yes | yes |
| `REDIS_HOST` | 1 | **no** | yes | yes |
| `REDIS_PASSWORD` | 1 | **no** | yes | yes |
| `REDIS_PORT` | 1 | **no** | yes | yes |
| `REDIS_URL` | 1 | yes | yes | yes |
| `REDIS_USERNAME` | 1 | **no** | yes | yes |
| `SUPER_ADMIN_EMAIL` | 1 | yes | yes | yes |
| `SUPER_ADMIN_PASSWORD_HASH` | 1 | yes | yes | yes |

## Referenced by deploy files but never read by JS/TS code (shell/infra-only; must be handled by the new entrypoint/compose/CDK)
- `DATABASE`
- `DB_USER`
- `FOUNDRY_DAEMON_HEADLESS`
- `FOUNDRY_DATA_DIR`
- `FOUNDRY_DEPLOY_CONFIG`
- `FOUNDRY_DEPLOY_TARGET`
- `FOUNDRY_HTTPS_HOST`
- `FOUNDRY_HTTPS_IMAGE`
- `FOUNDRY_HTTPS_PORT`
- `FOUNDRY_IMAGE`
- `FOUNDRY_IMAGE_SOURCE`
- `FOUNDRY_INSTALL_DRY_RUN`
- `FOUNDRY_INSTALL_NONINTERACTIVE`
- `FOUNDRY_INSTALL_TARGET`
- `FOUNDRY_KNOWN_INSECURE_SECRETS`
- `FOUNDRY_LOCAL_HTTPS`
- `FOUNDRY_LOCAL_PROJECT`
- `FOUNDRY_PORT`
- `FOUNDRY_PUBLIC_URL`
- `FOUNDRY_SECRET_FILE`
- `FOUNDRY_TLS_CERT_FILE`
- `FOUNDRY_TLS_KEY_FILE`
- `PGLITE_DIR`
- `PGLITE_PORT`
- `PORT`
- `POSTGRES_DB`
- `POSTGRES_IMAGE`
- `POSTGRES_PASSWORD`
- `POSTGRES_USER`
- `SUPER_ADMIN_PASSWORD`
