import hmac
import json
import os
import time
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Header, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from dotenv import load_dotenv

from gateway import Gateway, GatewayError
from providers import configured_providers

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env", override=False)
DEMO_TEAMS = {
    "engineering": {"key": "relay-demo-eng", "budget": 1_500_000, "capacity": 6000, "refill": 100},
    "research": {"key": "relay-demo-research", "budget": 750_000, "capacity": 4000, "refill": 60},
    "sandbox": {"key": "relay-demo-sandbox", "budget": 15_000, "capacity": 1500, "refill": 25},
}


class Message(BaseModel):
    role: Literal["system", "user", "assistant"] = "user"
    content: str = Field(min_length=1, max_length=12000)


class ChatRequest(BaseModel):
    messages: list[Message] = Field(min_length=1, max_length=20)
    model: str = Field(default="auto", min_length=1, max_length=100)
    max_tokens: int = Field(default=256, ge=1, le=2048)
    max_completion_tokens: int | None = Field(default=None, ge=1, le=2048)
    stream: Literal[False] = False


def create_app(database=None, demo=None, teams=None):
    demo = os.getenv("RELAY_DEMO", "1") == "1" if demo is None else demo
    if teams is None:
        teams = DEMO_TEAMS if demo else json.loads(os.getenv("RELAY_TEAMS_JSON", "{}"))
    if not teams or any(not cfg.get("key") or min(cfg["budget"], cfg["capacity"], cfg["refill"]) <= 0 for cfg in teams.values()):
        raise RuntimeError("Configure nonempty teams with positive budget, capacity, refill, and secret keys.")
    admin_key = os.getenv("RELAY_ADMIN_KEY", "")
    if not demo:
        keys = [cfg["key"] for cfg in teams.values()] + [admin_key]
        if any(not isinstance(key, str) or len(key) < 24 or key.startswith("REPLACE_") for key in keys) or len(set(keys)) != len(keys):
            raise RuntimeError("Live mode requires unique admin and team keys of at least 24 characters.")
    providers = configured_providers(demo)
    if not providers:
        raise RuntimeError("Enable at least one live provider before starting Relay.")
    # Vercel functions have a read-only application bundle. Their /tmp storage is
    # local to a function instance and may be discarded at any time.
    serverless = os.getenv("VERCEL") == "1"
    default_db = (Path("/tmp") if serverless else ROOT / "data") / ("relay-demo.db" if demo else "relay-live.db")
    db_path = database or os.getenv("RELAY_DB", str(default_db))
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    gateway = Gateway(db_path, providers, teams, demo)
    app = FastAPI(title="RelayLLM", version="1.1.0", description="Resilient multi-provider LLM gateway")
    app.state.gateway = gateway
    app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")

    def token(authorization):
        return authorization[7:] if authorization and authorization.startswith("Bearer ") else ""

    def authenticate(authorization):
        supplied = token(authorization)
        for name, config in teams.items():
            if hmac.compare_digest(supplied.encode(), config["key"].encode()):
                return name
        raise GatewayError(401, "unauthorized", "Provide a valid team API key as a Bearer token.")

    def authorize_admin(authorization):
        if not demo and not hmac.compare_digest(token(authorization).encode(), admin_key.encode()):
            raise GatewayError(401, "unauthorized", "Administrator key required.")

    @app.middleware("http")
    async def response_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        if request.url.path == "/" or request.url.path.startswith(("/api/", "/v1/")):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(GatewayError)
    async def handle_gateway_error(request: Request, exc: GatewayError):
        headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after else {}
        if exc.status == 401:
            headers["WWW-Authenticate"] = "Bearer"
        return JSONResponse(status_code=exc.status, content={"error": {"message": exc.message, "code": exc.code}}, headers=headers)

    @app.get("/", include_in_schema=False)
    def dashboard():
        return FileResponse(ROOT / "static" / "index.html")

    @app.get("/health")
    def health():
        with gateway.db() as db:
            db.execute("SELECT 1")
        return {"status": "ok", "mode": "demo" if demo else "live"}

    @app.get("/api/status")
    def status(authorization: str | None = Header(default=None)):
        authorize_admin(authorization)
        result = gateway.snapshot()
        result["storage"] = "instance-local" if serverless else "local-sqlite"
        return result

    @app.get("/v1/models")
    def models(authorization: str | None = Header(default=None)):
        authenticate(authorization)
        return {"object": "list", "data": [{"id": name, "object": "model", "created": 0, "owned_by": "relay"}
                for name in ["auto", *providers]]}

    @app.post("/v1/chat/completions")
    def chat(body: ChatRequest, authorization: str | None = Header(default=None), x_relay_scenario: str = Header(default="normal")):
        team = authenticate(authorization)
        if x_relay_scenario not in {"normal", "primary-down", "primary-timeout", "cloud-down", "all-down"}:
            raise GatewayError(400, "invalid_scenario", "Unknown simulation scenario.")
        if not demo and x_relay_scenario != "normal":
            raise GatewayError(400, "simulation_disabled", "Fault simulation is available only in demo mode.")
        preferred = body.model
        if preferred != "auto" and preferred not in providers:
            preferred = next((name for name, provider in providers.items() if provider.model == body.model), preferred)
        result = gateway.complete(team, [message.model_dump() for message in body.messages], body.max_completion_tokens or body.max_tokens, preferred, x_relay_scenario)
        return {"id": result["id"], "object": "chat.completion", "created": int(time.time()), "model": result["model"],
                "choices": [{"index": 0, "message": {"role": "assistant", "content": result["text"]}, "finish_reason": result["finish_reason"]}],
                "usage": {"prompt_tokens": result["usage"]["input_tokens"], "completion_tokens": result["usage"]["output_tokens"],
                          "total_tokens": sum(result["usage"].values())},
                "relay": {key: result[key] for key in ("provider", "cost_usd", "latency_ms", "fallback", "attempts")}}

    @app.get("/metrics", response_class=PlainTextResponse)
    def metrics(authorization: str | None = Header(default=None)):
        authorize_admin(authorization)
        state = gateway.snapshot()
        totals = state["totals"]
        lines = ["# TYPE relay_requests_total counter"]
        for status in ("succeeded", "failed", "blocked"):
            lines.append(f'relay_requests_total{{status="{status}"}} {totals[status] or 0}')
        lines += ["# TYPE relay_cost_usd_total counter", f'relay_cost_usd_total {totals["cost"]/1_000_000}',
                  "# TYPE relay_latency_p95_milliseconds gauge", f'relay_latency_p95_milliseconds {totals["p95_ms"]}',
                  "# TYPE relay_provider_completions_total counter"]
        for provider in state["providers"]:
            lines.append(f'relay_provider_completions_total{{provider="{provider["name"]}"}} {provider["completed"]}')
        lines.append("# TYPE relay_circuit_open gauge")
        for provider in state["providers"]:
            lines.append(f'relay_circuit_open{{provider="{provider["name"]}"}} {int(provider["state"] == "open")}')
        return PlainTextResponse("\n".join(lines) + "\n", media_type="text/plain; version=0.0.4")

    return app


app = create_app()
