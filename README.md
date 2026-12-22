# RelayLLM

**Fault-tolerant LLM gateway with live OpenAI, Anthropic and Ollama adapters, multi-tenant budgets, token-bucket admission control and provider failover.**

[Live interactive demo](https://vercel-relayllm.vercel.app/) · [API reference](https://vercel-relayllm.vercel.app/docs) · [Health](https://vercel-relayllm.vercel.app/health)

The hosted demo runs the real FastAPI gateway with simulated providers, allowing visitors to exercise routing and reliability without paid API access. Local Ollama inference is separately verified.

Relay is an infrastructure project for AI and backend engineering portfolios. Applications send chat requests to one API. Relay handles authentication, admission control, provider selection, failure recovery and telemetry before returning a completion.

![Relay dashboard showing a successful Anthropic fallback after an OpenAI outage](assets/dashboard.png)

## Quick start

Python 3.11 or newer is required. Without a `.env` file or environment configuration, the gateway defaults to a local simulation, with no API keys required and no provider charges incurred.

On Windows, open PowerShell in this directory and run:

```powershell
powershell -ExecutionPolicy Bypass -File .\start.ps1 -Demo
```

Alternatively, on any platform:

```bash
python -m venv .venv
# Activate the virtual environment for your platform.
pip install -r requirements.txt
python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

- Dashboard: https://vercel-relayllm.vercel.app/
- Interactive API documentation: https://vercel-relayllm.vercel.app/docs
- Prometheus exposition: https://vercel-relayllm.vercel.app/metrics

### Try the failure demo

1. Send a normal request from the request console. OpenAI is selected first.
2. Select **OpenAI returns 503** and send twice. The gateway fails over to Anthropic, and OpenAI's circuit opens.
3. Select **Normal operation** again. OpenAI is skipped until the 20-second cooldown ends. A single request then probes recovery.
4. Choose **Cloud providers down** to route through Ollama once both cloud providers fail or their circuits are open.
5. Select **Sandbox**, set max output tokens to 2048 and send. The gateway rejects the request before contacting a provider because the estimated reservation exceeds its daily budget.

The routing topology highlights the latest execution, with provider priority and circuit state driven by gateway telemetry. Click a provider node to prefer it on the next request. The request console, latency chart, team limits and searchable journal update from actual gateway state. The model answers in simulation mode are deterministic program output.

## Architecture

```mermaid
flowchart LR
  Client[Client / dashboard] --> API[FastAPI chat endpoint]
  API --> Auth[Team authentication]
  Auth --> Admission[Rate bucket + budget reservation]
  Admission --> Router[Priority router + circuit breakers]
  Router --> OpenAI[OpenAI adapter]
  Router --> Anthropic[Anthropic adapter]
  Router --> Ollama[Ollama adapter]
  Router --> Journal[Usage settlement + request journal]
  Admission <--> DB[(SQLite WAL)]
  Router <--> DB
  Journal --> DB
  DB --> Metrics[Metrics + dashboard]
  Metrics --> Prometheus --> Grafana
```

### Engineering decisions

| Component | Implementation |
| --- | --- |
| API | FastAPI with a chat-completion-style endpoint, input validation and OpenAPI docs |
| Authentication | Per-team Bearer keys and an administrator key for live telemetry |
| Admission control | Refillable token bucket with team-specific capacity and refill rate |
| Budgets | UTC daily limits, integer microdollar accounting, transactionally reserved estimated cost, settlement against reported usage |
| Routing | Ordered fallback on timeouts, network errors, provider credential/model failures (401, 403, 404), HTTP 408, 429 and 5xx responses |
| Breakers | Two consecutive transient errors, 20-second cooldown, exclusive half-open probe with a recovery lease |
| Persistence | SQLite WAL and immediate write transactions shared across processes using the same database file |
| Observability | Per-attempt status and latency, successful-request p95, request counters, estimated spend, provider/circuit metrics and request journal |
| Frontend | Responsive HTML, CSS and browser JavaScript consuming the live gateway API |
| Deployment | Dockerfile and Compose stack with Prometheus and Grafana provisioning |

SQLite keeps the local portfolio demo dependency-light and demonstrates transactional admission control. A multi-host deployment would need a shared transactional datastore and distributed coordination. Redis with Lua scripts is one possible implementation for that design.

## API example

PowerShell:

```powershell
$headers = @{ Authorization = 'Bearer relay-demo-eng'; 'X-Relay-Scenario' = 'primary-down' }
$body = @{
    model = 'auto'
    max_tokens = 256
    messages = @(@{ role = 'user'; content = 'Explain API rate limiting.' })
} | ConvertTo-Json -Depth 4
Invoke-RestMethod -Uri 'http://127.0.0.1:8000/v1/chat/completions' -Method Post -Headers $headers -ContentType 'application/json' -Body $body | ConvertTo-Json -Depth 8
```

The `relay` object provides the selected provider, attempted routes, cost estimate, latency and whether fallback was needed. Non-retryable provider failures return 502, unavailable routes return 503, authentication failure returns 401 and admission blocks return 429. A temporarily empty token bucket additionally returns `Retry-After`.

The demo keys are `relay-demo-eng`, `relay-demo-research`, and `relay-demo-sandbox`. The `model` field accepts `auto`, `openai`, `anthropic` or `ollama`. Streaming is outside the current API contract.

## Live providers

### Real local inference with Ollama

Install Ollama and choose a locally available model (run `ollama list`). For the small Qwen model used in the verified demo:

```bash
ollama pull qwen3:1.7b
python scripts/setup_local.py --model qwen3:1.7b
```

The setup script generates a private `.env` containing unique administrator and team keys. It preserves an existing `.env`. The application loads this file automatically, and environment variables take precedence. Restart the gateway without `-Demo` to use live inference.

Open the dashboard and enter `RELAY_ADMIN_KEY` from `.env`. Use the `key` inside `RELAY_TEAMS_JSON` in the request console. Ollama returns real model-generated text, actual token usage and measured latency. No cloud API key is required for a local Ollama server.

Run a reproducible live smoke test (change the URL if running on a different port):

```bash
python scripts/smoke_live.py --base-url http://127.0.0.1:8000 --provider ollama
```

This issues one real completion. Choosing a paid cloud provider may incur its configured API costs.

![Live RelayLLM dashboard displaying an actual response from Qwen via Ollama](assets/live-ollama.png)

### Cloud API configuration

Live mode requires an administrator key, a configuration of teams with private keys, and at least one provider to serve completions. Set environment variables before restarting the server. For example in PowerShell:

```powershell
$env:RELAY_DEMO = '0'
$env:RELAY_ADMIN_KEY = (python -c "import secrets;print(secrets.token_urlsafe(32))")
$teamKey = (python -c "import secrets;print(secrets.token_urlsafe(32))")
$env:RELAY_TEAMS_JSON = @{engineering=@{key=$teamKey;budget=1500000;capacity=12000;refill=200}} | ConvertTo-Json -Compress -Depth 4
$env:OPENAI_API_KEY = '<provider-key>'
$env:OPENAI_MODEL = 'gpt-4o-mini'
python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

Additional adapter configuration:

| Provider | Environment variables |
| --- | --- |
| OpenAI | `OPENAI_API_KEY`, `OPENAI_MODEL`, `OPENAI_URL`, `OPENAI_TIMEOUT`, `OPENAI_INPUT_MICRO`, `OPENAI_OUTPUT_MICRO` |
| Anthropic | `ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL`, `ANTHROPIC_URL`, `ANTHROPIC_TIMEOUT`, `ANTHROPIC_INPUT_MICRO`, `ANTHROPIC_OUTPUT_MICRO` |
| Ollama | `OLLAMA_ENABLED=1`, `OLLAMA_MODEL`, `OLLAMA_URL`, `OLLAMA_TIMEOUT`, optional `OLLAMA_API_KEY` |

`budget` is daily microdollars ($1 = 1,000,000 units). `capacity` and `refill` are request-admission tokens and tokens per second. Adapter prices are illustrative integer microdollars per token, configurable to match the model rates you choose. Provider-specific credentials and models should be configured locally. Fault injection is disabled in live mode.

The dashboard requests the administrator key in live mode, and the request console accepts a separate team key. Keys must be unique and at least 24 characters. Prometheus scrapes in a live deployment must also authenticate with the administrator key. `/v1/models` lists the available routing aliases for an authenticated team. The completion endpoint accepts both `max_tokens` and `max_completion_tokens` and returns a provider-specific termination reason. For production, verify your cloud model availability and configured prices against your account.

Provider integration references: [OpenAI Chat Completions](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create), [Anthropic Messages](https://platform.claude.com/docs/en/api/http/messages/create), [Ollama Chat API](https://docs.ollama.com/api/chat), and [Ollama thinking controls](https://docs.ollama.com/capabilities/thinking).

## Docker monitoring stack

With Docker and Compose installed:

```bash
docker compose up --build
```

The local development stack includes the gateway (8000), Prometheus (9090), and provisioned Grafana dashboard (3000). The ports bind to localhost and Grafana is configured for read-only anonymous demo viewing.

## Deployment

The Docker image runs as an unprivileged user and includes a health check. Use a separate persistent data volume for each environment. The included [deployment guide](deployment/README.md) covers local live Docker, a public HTTPS deployment, environment secrets, monitoring and GitHub Container Registry releases.

For a public portfolio preview, the included `render.yaml` configures a free web service running the actual FastAPI gateway in simulation mode. The demo has no paid provider keys and lets visitors try routing and failure scenarios. Free hosting can cold-start and loses the demo database on restart.

The `vercel.json` configuration deploys the same FastAPI application as a Vercel Function. The public demo uses instance-local scratch storage on Vercel; data can reset between instances and after cold starts.

## GitHub

Create an empty GitHub repository named `relayllm`, then initialize Git if starting from the ZIP and push the project.

```bash
git init -b main
git add .
git commit -m "Build RelayLLM multi-provider gateway"
git remote add origin https://github.com/YOUR_USERNAME/relayllm.git
git push -u origin main
```

If using the working folder with an initialized Git repository and commit, start at `git remote add origin`. The push runs the CI workflow (tests, JavaScript syntax, Docker image build and HTTP health smoke). Tagging a release such as `v1.1.0` triggers the container publishing workflow. Both workflows use GitHub's repository permissions and do not use AI provider secrets.

## Tests

```bash
python -m unittest discover -s tests -v
```

The 13-test suite validates successful routing, authentication, cloud failure, fallback, circuit opening and single-probe recovery, budget/rate admission, failed-request settlement, concurrent reservations, real adapter request/response contracts through mocked upstream HTTP responses, and serverless demo compatibility. The GitHub Actions workflow executes this suite on pushes and pull requests.

Local inference verification: a real Ollama `qwen3:1.7b` request returned HTTP 200 with 31 input and 53 output tokens (84 total) and 4,132 ms recorded gateway latency. The authenticated browser console also completed a real request. Cloud contracts were tested with mocked HTTP responses; paid API credentials and Docker were unavailable on the local machine.

## Scope and limitations

- Cost enforcement is based on conservative input estimates and configured prices. Upstream providers may bill failed or timed-out attempts, and their actual pricing/usage can differ. Relay records usage returned by successful providers.
- An interrupted server process can leave a pending reservation. The amount remains reserved until the UTC budget day rolls over, a conservative policy that favors spending control.
- Prompts, answers and provider secrets are excluded from the request journal. The journal stores request metadata and provider attempt status; database retention is manual in this version.
- Real API adapters are included. Local Ollama was verified end-to-end. The fault scenarios use simulation, while OpenAI and Anthropic request/response contracts are verified with mocks until valid cloud credentials are configured.

## Portfolio presentation

Suggested project title: **RelayLLM — Fault-Tolerant Multi-Provider AI Gateway**

Resume bullets you can use after reviewing the implementation and reproducing the tests:

- Built a FastAPI LLM gateway with three provider adapters, priority-based failover, circuit breakers, token-bucket rate limiting, and per-team spending quotas.
- Implemented atomic cost reservations and concurrent admission tests using SQLite transactions, plus request tracing, Prometheus metrics, and a live operations dashboard.

In an interview, demonstrate a 503 fault, show the fallback trace and circuit state, then explain the transaction that prevents simultaneous requests from exhausting the same daily budget.
