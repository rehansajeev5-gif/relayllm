"""Run one authenticated completion against an already configured live gateway."""
import argparse
import json
import os
from pathlib import Path

import httpx
from dotenv import load_dotenv


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--team", default="engineering")
    parser.add_argument("--provider", default="ollama")
    parser.add_argument("--timeout", type=float, default=180)
    args = parser.parse_args()
    load_dotenv(Path(__file__).resolve().parent.parent / ".env", override=False)
    teams = json.loads(os.getenv("RELAY_TEAMS_JSON", "{}"))
    if args.team not in teams:
        parser.error("Team does not exist in the local RELAY_TEAMS_JSON configuration.")
    headers = {"Authorization": f"Bearer {teams[args.team]['key']}"}
    with httpx.Client(base_url=args.base_url, timeout=args.timeout, headers=headers) as client:
        health = client.get("/health")
        health.raise_for_status()
        if health.json().get("mode") != "live":
            parser.error("Target is currently in demo mode; use a live gateway.")
        models = client.get("/v1/models")
        models.raise_for_status()
        if args.provider not in [item["id"] for item in models.json()["data"]]:
            parser.error("Requested provider is not configured on the live gateway.")
        response = client.post("/v1/chat/completions", json={"model": args.provider, "max_completion_tokens": 100,
                               "messages": [{"role": "user", "content": "What is a circuit breaker in an API gateway? Answer briefly."}]})
        response.raise_for_status()
        completion = response.json()
        print(json.dumps({"model": completion["model"], "response": completion["choices"][0]["message"]["content"],
                          "usage": completion["usage"], "relay": completion["relay"]}, indent=2))


if __name__ == "__main__":
    main()
