"""Provider adapters with a common response and failure contract."""
import os
import time
from dataclasses import dataclass, field

import httpx


class ProviderError(Exception):
    def __init__(self, reason, retryable=True):
        super().__init__(reason)
        self.reason = reason
        self.retryable = retryable


@dataclass(frozen=True)
class Completion:
    text: str
    input_tokens: int
    output_tokens: int
    finish_reason: str = "stop"


@dataclass(frozen=True)
class Provider:
    name: str
    model: str
    input_price: int  # microdollars per token (configurable sample rates)
    output_price: int
    endpoint: str
    key: str = field(default="", repr=False)
    timeout: float = 30

    def __post_init__(self):
        if not self.model or self.input_price < 0 or self.output_price < 0 or not 1 <= self.timeout <= 180:
            raise ValueError(f"Invalid settings for {self.name} provider")
        url = httpx.URL(self.endpoint)
        if url.scheme not in ("http", "https") or not url.host or url.username or url.password:
            raise ValueError(f"Invalid endpoint for {self.name} provider")

    def cost(self, input_tokens, output_tokens):
        return self.input_price * input_tokens + self.output_price * output_tokens

    def complete(self, messages, max_tokens, demo, scenario):
        if demo:
            return self._simulate(messages, max_tokens, scenario)
        headers = {"Content-Type": "application/json"}
        if self.name == "anthropic":
            headers.update({"x-api-key": self.key, "anthropic-version": "2023-06-01"})
            body = {"model": self.model, "max_tokens": max_tokens,
                    "messages": [m for m in messages if m["role"] != "system"]}
            system = "\n".join(m["content"] for m in messages if m["role"] == "system")
            if system:
                body["system"] = system
        elif self.name == "ollama" and not self.endpoint.rstrip("/").endswith("/v1/chat/completions"):
            body = {"model": self.model, "messages": messages, "stream": False,
                    "think": False, "options": {"num_predict": max_tokens}}
            if self.key:
                headers["Authorization"] = f"Bearer {self.key}"
        else:
            if self.key:
                headers["Authorization"] = f"Bearer {self.key}"
            body = {"model": self.model, "messages": messages, "max_completion_tokens": max_tokens, "stream": False}
        try:
            response = httpx.post(self.endpoint, headers=headers, json=body,
                                  timeout=httpx.Timeout(self.timeout, connect=min(5, self.timeout)))
        except httpx.TimeoutException as exc:
            raise ProviderError("timeout") from exc
        except httpx.RequestError as exc:
            raise ProviderError("network_error") from exc
        if response.status_code != 200:
            status = response.status_code
            raise ProviderError(f"http_{status}", retryable=status in (401, 403, 404, 408, 429) or status >= 500)
        try:
            data = response.json()
            if self.name == "anthropic":
                usage = data["usage"]
                tokens_in = usage["input_tokens"] + (usage.get("cache_creation_input_tokens") or 0) + (usage.get("cache_read_input_tokens") or 0)
                text = "\n".join(x["text"] for x in data["content"] if x["type"] == "text")
                result = Completion(text, tokens_in, usage["output_tokens"],
                                    "length" if data.get("stop_reason") == "max_tokens" else "content_filter" if data.get("stop_reason") == "refusal" else "stop")
            elif self.name == "ollama" and "message" in data:
                result = Completion(data["message"]["content"], data["prompt_eval_count"], data["eval_count"],
                                    "length" if data.get("done_reason") == "length" else "stop")
            else:
                usage = data["usage"]
                choice = data["choices"][0]
                text = choice["message"].get("content") or choice["message"].get("refusal") or ""
                result = Completion(text, usage["prompt_tokens"], usage["completion_tokens"], choice.get("finish_reason") or "stop")
            if not isinstance(result.text, str) or any(type(n) is not int or n < 0 for n in (result.input_tokens, result.output_tokens)):
                raise ValueError("Malformed completion usage or content")
            return result
        except (AttributeError, KeyError, IndexError, ValueError, TypeError) as exc:
            raise ProviderError("invalid_response") from exc

    def _simulate(self, messages, max_tokens, scenario):
        delays = {"openai": .22, "anthropic": .34, "ollama": .48}
        time.sleep(delays[self.name])
        if scenario == "all-down" or (self.name == "openai" and scenario == "primary-down"):
            raise ProviderError("http_503")
        if self.name == "openai" and scenario == "primary-timeout":
            time.sleep(.65)
            raise ProviderError("timeout")
        if self.name != "ollama" and scenario == "cloud-down":
            raise ProviderError("http_503")
        words = ("This is a simulated completion from " + self.name + ". "
                 "The gateway authenticated your request, checked its limits, and recorded the provider, "
                 "latency, and token usage. Live mode can submit the same request to configured models.").split()
        return Completion(" ".join(words[:max_tokens]), estimate_tokens(messages), min(len(words), max_tokens))


def estimate_tokens(messages):
    # UTF-8 bytes plus per-message framing is a deliberately conservative estimate.
    return 12 + sum(len(m["content"].encode("utf-8")) + 12 for m in messages)


def configured_providers(demo):
    providers = [
        Provider("openai", os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
                 int(os.getenv("OPENAI_INPUT_MICRO", "1")), int(os.getenv("OPENAI_OUTPUT_MICRO", "4")),
                 os.getenv("OPENAI_URL", "https://api.openai.com/v1/chat/completions"), os.getenv("OPENAI_API_KEY", ""), float(os.getenv("OPENAI_TIMEOUT", "30"))),
        Provider("anthropic", os.getenv("ANTHROPIC_MODEL", "claude-haiku-4-5"),
                 int(os.getenv("ANTHROPIC_INPUT_MICRO", "2")), int(os.getenv("ANTHROPIC_OUTPUT_MICRO", "8")),
                 os.getenv("ANTHROPIC_URL", "https://api.anthropic.com/v1/messages"), os.getenv("ANTHROPIC_API_KEY", ""), float(os.getenv("ANTHROPIC_TIMEOUT", "45"))),
        Provider("ollama", os.getenv("OLLAMA_MODEL", "qwen3:1.7b"), 0, 0,
                 os.getenv("OLLAMA_URL", "http://127.0.0.1:11434/api/chat"), os.getenv("OLLAMA_API_KEY", ""), float(os.getenv("OLLAMA_TIMEOUT", "120")))]
    return {p.name: p for p in providers if demo or (p.name != "ollama" and p.key) or (p.name == "ollama" and os.getenv("OLLAMA_ENABLED") == "1")}
