"""Prepare a private local environment for live Ollama inference."""
import argparse
import json
import secrets
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description="Configure Relay to use a local Ollama model.")
    parser.add_argument("--model", default="qwen3:1.7b")
    args = parser.parse_args()
    if not args.model or any(character in args.model for character in "\r\n\"' "):
        parser.error("Provide an Ollama model identifier, such as qwen3:1.7b.")
    destination = Path(__file__).resolve().parent.parent / ".env"
    teams = {"engineering": {"key": secrets.token_urlsafe(32), "budget": 1_500_000,
                            "capacity": 12000, "refill": 200}}
    lines = ["RELAY_DEMO=0", f"RELAY_ADMIN_KEY={secrets.token_urlsafe(32)}",
             f"RELAY_TEAMS_JSON='{json.dumps(teams, separators=(',', ':'))}'", "OLLAMA_ENABLED=1",
             f"OLLAMA_MODEL={args.model}", "OLLAMA_URL=http://127.0.0.1:11434/api/chat", "OLLAMA_TIMEOUT=120"]
    try:
        with destination.open("x", encoding="utf-8") as file:
            file.write("\n".join(lines) + "\n")
    except FileExistsError:
        print("A .env file already exists; it was preserved.")
        return
    print("Created a private .env with randomly generated administrator and team keys.")
    print("Start Relay, then use the keys in .env to access the live dashboard and submit requests.")


if __name__ == "__main__":
    main()
