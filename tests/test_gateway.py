import tempfile
import unittest
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import create_app
from gateway import Gateway, GatewayError
from providers import configured_providers


class GatewayTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = str(Path(self.temp.name) / "test.db")
        self.app = create_app(self.path, demo=True)
        self.client = TestClient(self.app)
        self.headers = {"Authorization": "Bearer relay-demo-eng"}
        self.body = {"messages": [{"role": "user", "content": "Hello"}], "max_tokens": 100}

    def tearDown(self):
        self.client.close()
        self.temp.cleanup()

    def chat(self, scenario="normal", body=None, headers=None):
        return self.client.post("/v1/chat/completions", json=body or self.body,
                                headers={**(headers or self.headers), "X-Relay-Scenario": scenario})

    def test_auth_and_normal_completion(self):
        self.assertEqual(self.chat(headers={"Authorization": "Bearer wrong"}).status_code, 401)
        response = self.chat()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["relay"]["provider"], "openai")
        self.assertFalse(response.json()["relay"]["fallback"])
        snapshot = self.client.get("/api/status").json()
        self.assertEqual(snapshot["totals"]["succeeded"], 1)
        self.assertGreater(snapshot["teams"][0]["spent"], 0)
        self.assertEqual(snapshot["teams"][0]["reserved"], 0)

    def test_failover_then_circuit_skips_primary(self):
        for _ in range(2):
            response = self.chat("primary-down").json()["relay"]
            self.assertEqual(response["provider"], "anthropic")
            self.assertEqual(response["attempts"][0]["reason"], "http_503")
        response = self.chat().json()["relay"]
        self.assertEqual(response["attempts"][0]["reason"], "circuit_open")
        self.assertEqual(response["provider"], "anthropic")
        self.assertIn('relay_circuit_open{provider="openai"} 1', self.client.get("/metrics").text)

    def test_cloud_failure_routes_to_local(self):
        response = self.chat("cloud-down").json()["relay"]
        self.assertEqual(response["provider"], "ollama")
        self.assertEqual(len(response["attempts"]), 3)

    def test_total_failure_releases_reservation(self):
        self.assertEqual(self.chat("all-down").status_code, 503)
        snapshot = self.client.get("/api/status").json()
        self.assertEqual(snapshot["requests"][0]["status"], "failed")
        self.assertEqual(snapshot["teams"][0]["reserved"], 0)

    def test_rate_limit_and_budget(self):
        headers = {"Authorization": "Bearer relay-demo-sandbox"}
        body = {**self.body, "max_tokens": 900}
        self.assertEqual(self.chat(body=body, headers=headers).status_code, 200)
        response = self.chat(body=body, headers=headers)
        self.assertEqual(response.json()["error"]["code"], "rate_limited")
        self.assertIn("retry-after", response.headers)
        body = {**self.body, "max_tokens": 2048}
        self.assertEqual(self.chat(body=body, headers=headers).json()["error"]["code"], "budget_exceeded")

    def test_provider_recovery_allows_single_probe(self):
        clock = [1000]
        gateway = Gateway(str(Path(self.temp.name)/"circuit.db"), configured_providers(True), self.app.state.gateway.teams, clock=lambda: clock[0])
        for _ in range(2):
            generation = gateway.acquire_provider("openai")
            gateway.provider_result("openai", generation, False)
        self.assertIsNone(gateway.acquire_provider("openai"))
        clock[0] += 21
        probe = gateway.acquire_provider("openai")
        self.assertIsNotNone(probe)
        self.assertIsNone(gateway.acquire_provider("openai"))
        gateway.provider_result("openai", probe, True)
        self.assertIsNotNone(gateway.acquire_provider("openai"))

    def test_concurrent_reservations_cannot_oversubscribe(self):
        config = {"test": {"budget": 1000, "capacity": 10000, "refill": 10, "key": "key"}}
        gateway = Gateway(str(Path(self.temp.name)/"concurrent.db"), configured_providers(True), config)
        def reserve(index):
            try:
                gateway.reserve(str(index), "test", "auto", 10, 400)
                return True
            except GatewayError:
                return False
        with ThreadPoolExecutor(max_workers=8) as pool:
            outcomes = list(pool.map(reserve, range(8)))
        self.assertEqual(sum(outcomes), 2)
        self.assertEqual(gateway.snapshot()["teams"][0]["reserved"], 800)

    def test_serverless_demo_reports_instance_local_storage_and_serves_ui(self):
        with patch.dict(os.environ, {"VERCEL": "1"}):
            app = create_app(str(Path(self.temp.name) / "serverless.db"), demo=True)
            with TestClient(app) as client:
                self.assertEqual(client.get("/api/status").json()["storage"], "instance-local")
                self.assertIn("Gateway control room", client.get("/").text)
                self.assertEqual(client.get("/static/style.css").status_code, 200)


if __name__ == "__main__":
    unittest.main()
