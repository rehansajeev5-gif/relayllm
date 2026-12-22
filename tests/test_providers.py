import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from app import create_app
from providers import Provider, ProviderError


class ProviderContractTests(unittest.TestCase):
    def setUp(self):
        self.messages = [{"role": "system", "content": "Be concise."}, {"role": "user", "content": "Hello"}]

    @patch("providers.httpx.post")
    def test_openai_request_and_usage(self, post):
        post.return_value = httpx.Response(200, json={"choices": [{"message": {"content": "Hello!"}, "finish_reason": "length"}],
                            "usage": {"prompt_tokens": 21, "completion_tokens": 3}})
        provider = Provider("openai", "test-model", 1, 4, "https://example.org/v1/chat/completions", "test-key")
        result = provider.complete(self.messages, 64, False, "normal")
        self.assertEqual(post.call_args.kwargs["json"]["max_completion_tokens"], 64)
        self.assertEqual(post.call_args.kwargs["headers"]["Authorization"], "Bearer test-key")
        self.assertEqual((result.text, result.input_tokens, result.output_tokens, result.finish_reason), ("Hello!", 21, 3, "length"))

    @patch("providers.httpx.post")
    def test_anthropic_system_prompt_and_cache_usage(self, post):
        post.return_value = httpx.Response(200, json={"content": [{"type": "text", "text": "Hello"}], "stop_reason": "end_turn",
                            "usage": {"input_tokens": 9, "output_tokens": 2, "cache_read_input_tokens": 5}})
        provider = Provider("anthropic", "test-model", 2, 8, "https://example.org/v1/messages", "test-key")
        result = provider.complete(self.messages, 64, False, "normal")
        self.assertEqual(post.call_args.kwargs["json"]["system"], "Be concise.")
        self.assertEqual(post.call_args.kwargs["headers"]["anthropic-version"], "2023-06-01")
        self.assertEqual(result.input_tokens, 14)

    @patch("providers.httpx.post")
    def test_ollama_native_contract(self, post):
        post.return_value = httpx.Response(200, json={"message": {"content": "Local answer"}, "prompt_eval_count": 12, "eval_count": 5, "done_reason": "stop"})
        provider = Provider("ollama", "qwen3:1.7b", 0, 0, "http://127.0.0.1:11434/api/chat", timeout=120)
        result = provider.complete(self.messages, 64, False, "normal")
        self.assertFalse(post.call_args.kwargs["json"]["think"])
        self.assertEqual(post.call_args.kwargs["json"]["options"]["num_predict"], 64)
        self.assertEqual(result.text, "Local answer")

    @patch("providers.httpx.post")
    def test_transient_and_malformed_responses(self, post):
        provider = Provider("openai", "test-model", 1, 4, "https://example.org/v1/chat/completions", "test-key")
        for status in (400, 401, 429, 503):
            post.return_value = httpx.Response(status)
            with self.assertRaises(ProviderError) as error:
                provider.complete(self.messages, 64, False, "normal")
            self.assertEqual(error.exception.retryable, status != 400)
        post.return_value = httpx.Response(200, json={"choices": []})
        with self.assertRaises(ProviderError):
            provider.complete(self.messages, 64, False, "normal")

    @patch("providers.httpx.post")
    def test_live_api_fallback_and_authentication(self, post):
        post.side_effect = [httpx.Response(429), httpx.Response(200, json={"content": [{"type": "text", "text": "Fallback answer"}],
                            "usage": {"input_tokens": 12, "output_tokens": 3}})]
        teams = {"engineering": {"key": "team-test-abcdefghijklmnopqrstuvwxyz", "budget": 100000, "capacity": 6000, "refill": 100}}
        variables = {"RELAY_ADMIN_KEY": "admin-test-abcdefghijklmnopqrstuvwxyz", "OPENAI_API_KEY": "openai-test-key", "ANTHROPIC_API_KEY": "anthropic-test-key", "OLLAMA_ENABLED": "0"}
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, variables):
            app = create_app(str(Path(directory) / "test.db"), demo=False, teams=teams)
            with TestClient(app) as client:
                self.assertEqual(client.get("/api/status").status_code, 401)
                headers = {"Authorization": "Bearer " + teams["engineering"]["key"]}
                self.assertEqual(client.get("/v1/models", headers=headers).status_code, 200)
                body = {"model": "auto", "messages": self.messages, "max_completion_tokens": 64}
                result = client.post("/v1/chat/completions", json=body, headers=headers)
                self.assertEqual(result.status_code, 200)
                self.assertEqual(result.json()["relay"]["provider"], "anthropic")
                self.assertEqual(result.json()["choices"][0]["message"]["content"], "Fallback answer")
                self.assertTrue(result.json()["relay"]["fallback"])
                self.assertEqual(client.post("/v1/chat/completions", json=body, headers={**headers, "X-Relay-Scenario": "all-down"}).status_code, 400)


if __name__ == "__main__":
    unittest.main()
