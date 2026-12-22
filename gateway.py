"""Durable rate limits, cost reservations, circuit breakers and request telemetry."""
import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone

from providers import ProviderError, estimate_tokens


class GatewayError(Exception):
    def __init__(self, status, code, message, retry_after=None):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message
        self.retry_after = retry_after


class Gateway:
    def __init__(self, path, providers, teams, demo=True, clock=time.time):
        self.path, self.providers, self.teams, self.demo, self.clock = path, providers, teams, demo, clock
        with self.db() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS budgets(team TEXT, day TEXT, spent INTEGER DEFAULT 0,
                    reserved INTEGER DEFAULT 0, PRIMARY KEY(team, day));
                CREATE TABLE IF NOT EXISTS buckets(team TEXT PRIMARY KEY, tokens REAL, updated REAL);
                CREATE TABLE IF NOT EXISTS circuits(provider TEXT PRIMARY KEY, failures INTEGER DEFAULT 0,
                    open_until REAL DEFAULT 0, probe_until REAL DEFAULT 0, generation INTEGER DEFAULT 0);
                CREATE TABLE IF NOT EXISTS requests(id TEXT PRIMARY KEY, team TEXT, created REAL, day TEXT,
                    status TEXT, requested TEXT, provider TEXT, latency INTEGER DEFAULT 0,
                    input_tokens INTEGER DEFAULT 0, output_tokens INTEGER DEFAULT 0, cost INTEGER DEFAULT 0,
                    reserved INTEGER DEFAULT 0, attempts TEXT DEFAULT '[]', error TEXT DEFAULT '');
                CREATE INDEX IF NOT EXISTS requests_created ON requests(created DESC);
            """)

    @contextmanager
    def db(self, write=False):
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
            if write:
                db.commit()
        except BaseException:
            if write:
                db.rollback()
            raise
        finally:
            db.close()

    def day(self):
        return datetime.fromtimestamp(self.clock(), timezone.utc).date().isoformat()

    def reserve(self, request_id, team, requested, tokens, amount):
        config, now, day = self.teams[team], self.clock(), self.day()
        error = None
        with self.db(write=True) as db:
            db.execute("INSERT OR IGNORE INTO budgets(team, day) VALUES (?,?)", (team, day))
            budget = db.execute("SELECT * FROM budgets WHERE team=? AND day=?", (team, day)).fetchone()
            row = db.execute("SELECT * FROM buckets WHERE team=?", (team,)).fetchone()
            available = config["capacity"] if row is None else min(config["capacity"], row["tokens"] + max(0, now-row["updated"])*config["refill"])
            if budget["spent"] + budget["reserved"] + amount > config["budget"]:
                error = GatewayError(429, "budget_exceeded", "This team's daily cost budget is exhausted.")
            elif tokens > config["capacity"]:
                error = GatewayError(429, "rate_limited", "Request exceeds this team's maximum token-bucket capacity.")
            elif tokens > available:
                retry = max(1, int((tokens-available)/config["refill"] + .999))
                error = GatewayError(429, "rate_limited", "This team's token bucket has insufficient capacity.", retry)
            else:
                available -= tokens
                db.execute("UPDATE budgets SET reserved=reserved+? WHERE team=? AND day=?", (amount, team, day))
            db.execute("INSERT INTO buckets VALUES (?,?,?) ON CONFLICT(team) DO UPDATE SET tokens=excluded.tokens, updated=excluded.updated", (team, available, now))
            db.execute("INSERT INTO requests(id, team, created, day, status, requested, reserved, error) VALUES (?,?,?,?,?,?,?,?)",
                       (request_id, team, now, day, "blocked" if error else "pending", requested, 0 if error else amount, error.code if error else ""))
        if error:
            raise error

    def acquire_provider(self, provider):
        now = self.clock()
        with self.db(write=True) as db:
            db.execute("INSERT OR IGNORE INTO circuits(provider) VALUES (?)", (provider,))
            row = db.execute("SELECT * FROM circuits WHERE provider=?", (provider,)).fetchone()
            if row["open_until"] > now or row["probe_until"] > now:
                return None
            generation = row["generation"]
            if row["open_until"]:
                generation += 1
                db.execute("UPDATE circuits SET probe_until=?, generation=? WHERE provider=?", (now+self.providers[provider].timeout+10, generation, provider))
            return generation

    def provider_result(self, provider, generation, success, retryable=True):
        with self.db(write=True) as db:
            row = db.execute("SELECT * FROM circuits WHERE provider=?", (provider,)).fetchone()
            if row["generation"] != generation:
                return
            if success or not retryable:
                db.execute("UPDATE circuits SET failures=0,open_until=0,probe_until=0 WHERE provider=?", (provider,))
            else:
                failures = row["failures"] + 1
                if failures >= 2 or row["open_until"]:
                    db.execute("UPDATE circuits SET failures=?,open_until=?,probe_until=0,generation=generation+1 WHERE provider=?", (failures, self.clock()+20, provider))
                else:
                    db.execute("UPDATE circuits SET failures=? WHERE provider=?", (failures, provider))

    def settle(self, request_id, status, attempts, elapsed, provider=None, result=None, error=""):
        cost = self.providers[provider].cost(result.input_tokens, result.output_tokens) if result else 0
        with self.db(write=True) as db:
            record = db.execute("SELECT * FROM requests WHERE id=?", (request_id,)).fetchone()
            db.execute("UPDATE budgets SET reserved=reserved-?,spent=spent+? WHERE team=? AND day=?", (record["reserved"], cost, record["team"], record["day"]))
            db.execute("UPDATE requests SET status=?,provider=?,latency=?,input_tokens=?,output_tokens=?,cost=?,reserved=0,attempts=?,error=? WHERE id=?",
                       (status, provider, elapsed, result.input_tokens if result else 0, result.output_tokens if result else 0, cost, json.dumps(attempts), error, request_id))

    def complete(self, team, messages, max_tokens, preferred, scenario):
        if preferred != "auto" and preferred not in self.providers:
            raise GatewayError(400, "provider_unavailable", "The requested provider is not configured.")
        order = list(self.providers)
        if preferred != "auto":
            order.remove(preferred)
            order.insert(0, preferred)
        if not order:
            raise GatewayError(503, "no_providers", "Configure at least one provider.")
        request_id = "req_" + uuid.uuid4().hex[:16]
        input_tokens = estimate_tokens(messages)
        reservation = max(self.providers[name].cost(input_tokens, max_tokens) for name in order)
        self.reserve(request_id, team, preferred, input_tokens+max_tokens, reservation)
        started = time.perf_counter()
        attempts, result, selected = [], None, None
        error = "providers_unavailable"
        try:
            for name in order:
                generation = self.acquire_provider(name)
                if generation is None:
                    attempts.append({"provider": name, "status": "skipped", "reason": "circuit_open", "latency_ms": 0})
                    continue
                attempt_start = time.perf_counter()
                try:
                    result = self.providers[name].complete(messages, max_tokens, self.demo, scenario)
                except ProviderError as exc:
                    self.provider_result(name, generation, False, exc.retryable)
                    attempts.append({"provider": name, "status": "failed", "reason": exc.reason, "latency_ms": round((time.perf_counter()-attempt_start)*1000)})
                    if not exc.retryable:
                        error = "provider_rejected"
                        break
                else:
                    self.provider_result(name, generation, True)
                    attempts.append({"provider": name, "status": "success", "reason": "completed", "latency_ms": round((time.perf_counter()-attempt_start)*1000)})
                    selected = name
                    break
        finally:
            elapsed = round((time.perf_counter()-started)*1000)
            self.settle(request_id, "success" if selected else "failed", attempts, elapsed, selected, result if selected else None, "" if selected else error)
        if selected is None:
            raise GatewayError(502 if error == "provider_rejected" else 503, error, "No provider completed the request.")
        return {"id": request_id, "provider": selected, "model": self.providers[selected].model,
                "text": result.text, "finish_reason": result.finish_reason, "usage": {"input_tokens": result.input_tokens, "output_tokens": result.output_tokens},
                "cost_usd": self.providers[selected].cost(result.input_tokens, result.output_tokens)/1_000_000,
                "latency_ms": elapsed, "fallback": selected != order[0], "attempts": attempts}

    def snapshot(self):
        now, day = self.clock(), self.day()
        with self.db() as db:
            rows = [dict(r) for r in db.execute("SELECT * FROM requests WHERE status != 'pending' ORDER BY created DESC LIMIT 100")]
            totals = dict(db.execute("SELECT COUNT(*) total, SUM(status='success') succeeded, SUM(status='failed') failed, SUM(status='blocked') blocked, COALESCE(SUM(cost),0) cost FROM requests WHERE status != 'pending'").fetchone())
            latencies = [r[0] for r in db.execute("SELECT latency FROM requests WHERE status='success' ORDER BY latency")]
            circuits = {r["provider"]: dict(r) for r in db.execute("SELECT * FROM circuits")}
            budgets = {r["team"]: dict(r) for r in db.execute("SELECT * FROM budgets WHERE day=?", (day,))}
            buckets = {r["team"]: dict(r) for r in db.execute("SELECT * FROM buckets")}
        for row in rows:
            row["attempts"] = json.loads(row["attempts"])
        provider_stats = []
        with self.db() as db:
            for name, provider in self.providers.items():
                circuit = circuits.get(name, {})
                opened = circuit.get("open_until", 0)
                state = "open" if opened > now else "half-open" if opened else "closed"
                completed = db.execute("SELECT COUNT(*) FROM requests WHERE provider=? AND status='success'", (name,)).fetchone()[0]
                provider_stats.append({"name": name, "model": provider.model, "state": state, "failures": circuit.get("failures", 0), "completed": completed, "retry_in": max(0, round(opened-now))})
        teams = []
        for name, config in self.teams.items():
            budget, bucket = budgets.get(name, {}), buckets.get(name)
            available = config["capacity"] if not bucket else min(config["capacity"], bucket["tokens"]+max(0, now-bucket["updated"])*config["refill"])
            teams.append({"name": name, "budget": config["budget"], "spent": budget.get("spent", 0), "reserved": budget.get("reserved", 0), "capacity": config["capacity"], "available": round(available), "refill": config["refill"]})
        totals["p95_ms"] = latencies[max(0, (95*len(latencies)+99)//100-1)] if latencies else 0
        return {"demo": self.demo, "totals": totals, "requests": rows, "providers": provider_stats, "teams": teams}
