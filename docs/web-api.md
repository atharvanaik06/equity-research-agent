# Docker and FastAPI web backend

This is the backend foundation for a web frontend. The existing Streamlit app and
CLI continue to work independently. A browser sign-in page is not included yet.

## Recommended starting stack

Use Railway for the Docker service and Supabase Auth for Google sign-in. The first
version stores research history in SQLite on a persistent Railway volume; it does
not need a paid database service. Add a React frontend that signs in through
Supabase, collects a provider API key, submits a run and polls its status.

Prices checked December 29, 2026; hosting, storage, bandwidth and model usage are
separate costs, and the smallest instance may not have enough memory for this app.

| Service | Published starting price | Fit |
| --- | --- | --- |
| [Railway Hobby](https://docs.railway.com/pricing/understanding-your-bill) | $5/month minimum, including $5 usage; excess billed separately | Recommended for the initial Docker API and persistent volume |
| [Render](https://render.com/hosting/web-apps) | $7/month web service; database/storage extra | Another straightforward managed container option |
| [AWS Lightsail containers](https://aws.amazon.com/lightsail/pricing/) | $7/month for 512 MB; $10/month for 1 GB | AWS option; this SQLite version needs a suitable persistent-storage design before deploying here |
| [Supabase Auth](https://supabase.com/pricing) | Free tier: 50,000 monthly active users; projects pause after one inactive week | Sign-in provider; Pro starts at $25/month |

Railway is a simplicity recommendation, not a claim that it always costs less
than AWS. Measure memory use under representative research before setting capacity.
Model and optional Tavily charges go to the keys supplied by each user.

## Sign-in and credentials

1. The frontend uses Supabase's SDK and Google OAuth with its PKCE flow.
2. The frontend sends the Supabase **access token** in `Authorization: Bearer ...`
   on API requests. Never send a Google ID token as the API bearer token.
3. FastAPI verifies the session by calling the configured project's
   `/auth/v1/user` endpoint. It derives the workspace from the returned user ID;
   the client cannot select a different workspace. Anonymous users are rejected.
4. A signed-in user enters an OpenAI or Anthropic API key and optionally a Tavily
   key. Those keys are submitted with each research request over HTTPS.
5. Credentials remain in the request/job's memory while it runs. They are not
   written to environment variables, databases or API responses. Request secrets
   are registered with the trace redactor; validation errors do not echo input.
   Python does not guarantee immediate zeroing of freed memory.

The backend receives keys in order to call providers. Keep keys out of frontend
localStorage, URLs, analytics and browser error reports. Use a password field and
keep the value in component memory; clear it on logout. Do not enable request-body
logging or model SDK debug logging. API jobs use local traces, without enabling
hosted LangSmith delivery. A remembered-key vault can be added as a separate feature.

See [Supabase Google sign-in](https://supabase.com/docs/guides/auth/social-sign-in/auth-google)
and [server-verified user retrieval](https://supabase.com/docs/reference/python/auth-getuser).
OAuth authenticates the user; it does not import OpenAI/Anthropic API credentials.

## Run the offline Docker demo

```bash
docker compose up --build
```

Open `http://localhost:8000/docs`. `POST /v1/demo` runs synthetic ACME research,
then `GET /v1/runs/{id}` returns progress and the completed report. Demo mode has
one shared local workspace and rejects live submissions even if a key is supplied.
Compose binds only to `127.0.0.1` and persists history in a named Docker volume.
Do not publish demo mode as an authenticated multi-user service.

Without Docker:

```bash
python -m pip install -e '.[api,dev]'
API_AUTH_MODE=demo python -m uvicorn equity_research.api:app --host 127.0.0.1 --port 8000
```

## Configure authenticated use

Create a Supabase project, enable the Google provider, and configure the Google
OAuth client and authorized Supabase callback URL using its dashboard. Set the
frontend Site URL and allowlist its exact redirect URLs in Supabase. The future
frontend will use the project URL and publishable key with `supabase-js`.

Set these backend environment variables (or use `.env` with Docker Compose):

```dotenv
API_AUTH_MODE=supabase
API_SUPABASE_URL=https://YOUR_PROJECT.supabase.co
API_SUPABASE_PUBLISHABLE_KEY=sb_publishable_YOUR_KEY
API_CORS_ORIGINS=["https://YOUR_FRONTEND_DOMAIN"]
API_ALLOWED_MODELS=["openai/gpt-4o-mini"]
RESEARCH_SEC_USER_AGENT=EquityResearch your-contact@example.com
RESEARCH_MAX_RUN_USD=0.02
RESEARCH_DAILY_USD=0.10
```

Use the **publishable** Supabase key, never a secret/service-role key. Startup
rejects missing auth configuration and wildcard CORS origins. No provider key
belongs in this deployment's environment. The API supports allowlisted
`openai/...` and `anthropic/...` models at their standard public endpoints; custom
base URLs and arbitrary providers are not accepted from clients.

For a model absent from the installed rate card, configure verified USD per
million input/output tokens using `RESEARCH_MODEL_RATES`, for example a JSON
mapping of exact model names to `[input_price, output_price]`. Do not invent a
price to bypass the check. The default budgets are deliberately small and can
stop complex research. Reservations use estimated prices and are not a guarantee
of the provider's final bill. Tavily usage is not included in model-token budgets.

For a direct Uvicorn launch, add `--env-file .env` to load the file. The API does
not otherwise load `.env` implicitly. Changes to configuration require a restart.

## HTTP contract

`GET /healthz` is public. All `/v1` routes require a verified Supabase session in
authenticated mode. Interactive OpenAPI documentation is at `/docs`.

| Route | Result |
| --- | --- |
| `GET /v1/me` | Current workspace identity and demo-mode flag |
| `GET /v1/models` | Operator-approved model IDs |
| `POST /v1/runs` | `202` with `{id, status}`; starts live research |
| `POST /v1/demo` | `202` with `{id, status}`; starts the offline fixture |
| `GET /v1/runs?limit=20&offset=0` | Current user's recent runs; maximum page size 100 |
| `GET /v1/runs/{id}` | Status, metadata, and `result` once completed |

Example live request body (use an actual user-supplied key only at runtime):

```json
{
  "request": {
    "question": "What was AAPL revenue growth for 2024?",
    "tickers": ["AAPL"],
    "annual_periods": 3
  },
  "model": "openai/gpt-4o-mini",
  "api_key": "USER_SUPPLIED_KEY",
  "architecture": "hybrid"
}
```

Optional `tavily_api_key` enables web search. API jobs do not fall back to a shared
Tavily key. The existing engine accepts up to three tickers per request.
`architecture` can be `hybrid` or `workflow`.

Poll about every two seconds until the status is `Complete`, `Partial`, `Failed`
or `Interrupted`. Partial reports retain evidence and limitations. A second
concurrent job for the same user returns `409`; global capacity exhaustion
returns `429` with `Retry-After`. Unknown runs and another user's runs both return
`404`. Research has server-owned time, token and estimated spending limits.
Workbook exports remain available through the local app, not this API.

## Deploy to Railway

1. Connect this repository to a new Railway service. `railway.toml` selects the
   Dockerfile and `/healthz` check. This step creates paid infrastructure.
2. Mount a persistent volume at `/app/data` and set `API_DATA_DIR=/app/data`.
   Ensure UID/GID `10001:10001` can write to the mounted directory. The image runs
   as that non-root user; a mount can replace its image-time directory permissions.
3. Set authenticated environment variables above, set a service memory limit,
   and configure a hosting spending alert/limit in Railway. Generate an HTTPS URL.
4. Run **one replica and one Uvicorn worker**. Disable service sleeping while
   background jobs need to finish. Configure deployment overlap to avoid two
   instances owning the same volume. The directory lock intentionally rejects
   a second worker. Allow graceful shutdown time for active research where supported.
5. Configure the frontend's API URL, exact CORS origin and Supabase redirects.
   Verify Google sign-in, submitting a small live job with your own key, and that
   another account cannot retrieve it before opening the app to users.

Do not put secrets in build arguments or Docker images. `.dockerignore` allows
only source Python files and package metadata into the build context.

## Current scope and next steps

The API reuses the existing research graph, isolates provider clients, and saves
history/traces/spending separately for each user. Up to two jobs run concurrently
by default (`API_MAX_CONCURRENT_RUNS`). A restart marks unfinished jobs interrupted;
it does not automatically retry potentially billed requests or retain their keys.

Next: build the frontend sign-in, credential entry, question form and report views.
Live OAuth still requires project configuration and an end-to-end browser check.
Before broad public traffic, add per-user request-rate limits, storage retention,
backups, monitoring and a proxy request-size limit. For multiple replicas, move
history to Postgres and jobs to a durable queue with a deliberate credential-lifetime
design. This implementation intentionally has no durable job retries, saved-key
vault, distributed scheduler or automatic deployment.

Validation:

```bash
python -m pip install -e '.[api,ui,dev]'
python -m pytest -q
ruff check src tests
```
