# Deploy RelayLLM

## Configure secrets

Copy `.env.example` to `.env`, replace the placeholder keys with unique random values, and enable at least one real provider. Generate keys with `python -c "import secrets;print(secrets.token_urlsafe(32))"`. Keep `.env` on the deployment host. The repository ignores it and Docker's build context excludes it.

Cloud providers are enabled when their API key is present. Ollama is enabled explicitly with `OLLAMA_ENABLED=1`. In a container, point `OLLAMA_URL` to a reachable Ollama server. If it runs on the Docker host, set `OLLAMA_URL=http://host.docker.internal:11434/api/chat` and configure the Ollama host bind address and firewall to allow that Docker network. For cloud-only deployments, set `OLLAMA_ENABLED=0`.

## Local live Docker

```bash
docker compose -f compose.live.yaml up --build -d
docker compose -f compose.live.yaml ps
curl http://127.0.0.1:8000/health
```

The gateway binds to loopback, requires both administrator and team API keys, and persists state in the `relay-live-data` volume.

## Public HTTPS on a single server

1. Provision a host with Docker and Compose, then clone the GitHub repository.
2. Set a DNS A/AAAA record for a domain pointing to the server, and permit ports 80 and 443 in its firewall.
3. Create `.env` from the example and configure your team keys and cloud or reachable local providers. Set `RELAY_DOMAIN` to the domain.
4. Run `docker compose -f compose.production.yaml up --build -d`.
5. Visit `https://YOUR_DOMAIN/health`, then load the dashboard and log in with the administrator key.

The Caddy reverse proxy handles external HTTPS. The application container has no directly published port in this profile. It uses a dedicated persistent SQLite volume, a health check and restart policy. The proxy enforces a maximum request body size. All real chat requests require authentication and telemetry endpoints require an administrator key.

To inspect deployment logs, use `docker compose -f compose.production.yaml logs --tail=100 gateway caddy`. To upgrade, pull the desired repository revision and rerun the compose command. Preserve the data volume when upgrading, and back up the SQLite database with its online backup interface before migrations. This is a single-host deployment profile. Multi-host scaling requires shared persistent storage, distributed admission and circuit state, and an appropriate security and retention policy.

## Public portfolio preview

The included `render.yaml` deploys a free public portfolio demo with no paid provider credentials. The dashboard and FastAPI gateway run on the hosted service, and the simulation providers exercise real routing, budgets, circuit breakers and telemetry. SQLite demo state is ephemeral on the free plan and the service may cold-start after inactivity. This profile limits concurrent HTTP connections and uses shared demo team budgets. Real cloud keys should never be embedded in a public browser client or repository. See [Render's FastAPI deployment guide](https://render.com/docs/deploy-fastapi) and [free plan limitations](https://render.com/docs/free).

### Vercel

Import the GitHub repository into Vercel using its FastAPI framework preset. The root `app.py` exports the ASGI application and `vercel.json` packages the dashboard assets. Keep `RELAY_DEMO=1` for the public portfolio deployment. The demo automatically writes SQLite to `/tmp` because the function bundle is read-only. Database state is local to a function instance, and it can reset during scaling or cold starts. Shared durable quotas, spend accounting and circuit state would require an external transactional datastore before enabling real paid providers on a multi-instance deployment. See [Vercel's FastAPI guide](https://vercel.com/docs/frameworks/backend/fastapi).

## GitHub Container Registry

The publish workflow builds a container and pushes it to `ghcr.io/<owner>/<repository>:<tag>` when a version tag is pushed or the workflow is manually dispatched. GitHub controls the package visibility and permissions. To publish a release after the main branch is pushed:

```bash
git tag v1.1.0
git push origin v1.1.0
```

For a registry-driven deployment, replace the gateway service's `build: .` setting with an `image:` reference to the desired tagged GHCR image and authenticate the deployment host to the registry if the package is private. See [GitHub container publishing documentation](https://docs.github.com/en/actions/tutorials/publish-packages/publish-docker-images).

## Monitoring and validation

The demo Compose stack provisions Prometheus and Grafana. In a live environment, set Prometheus's scrape authorization credentials to the admin key through a protected secret mechanism. Verify `/health`, `GET /v1/models` and a successful completion with your team key, then inspect `/api/status` and `/metrics` with the administrator key.

The deployment files are ready for a Docker-capable host. Their execution depends on your selected host, network, provider credentials and domain. The local test environment did not have Docker installed; the GitHub Actions CI workflow performs the container build and smoke test when pushed.
