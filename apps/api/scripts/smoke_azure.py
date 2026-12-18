"""Manually verify streaming against an Azure AI Foundry deployment."""

import argparse
import asyncio
import os
from pathlib import Path

from dotenv import load_dotenv

from app.providers import (
    ChatRequest,
    EnvCredentialResolver,
    ErrorEvent,
    MessageEnd,
    NeutralMessage,
    ProviderConfig,
    ProviderRegistry,
    TextDelta,
    TextPart,
    UsageEvent,
)
from app.providers.registry import register_builtin_adapters


async def smoke(deployment: str) -> int:
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    key = os.environ.get("AZURE_FOUNDRY_API_KEY")
    base_url = os.environ.get("AZURE_FOUNDRY_BASE_URL")
    if not key or not base_url:
        print("Set AZURE_FOUNDRY_API_KEY and AZURE_FOUNDRY_BASE_URL before running.")
        return 1

    registry = ProviderRegistry()
    register_builtin_adapters(registry)
    adapter = registry.create(
        ProviderConfig(
            id="smoke",
            type="azure_foundry",
            name="Azure AI Foundry",
            base_url=base_url,
            credential_ref="AZURE_FOUNDRY_API_KEY",
        ),
        EnvCredentialResolver(),
    )
    request = ChatRequest(
        model=deployment,
        messages=[
            NeutralMessage(role="user", content=[TextPart(text="Say hello briefly.")])
        ],
    )
    # Keep a possible partial key buffered across adjacent text deltas.
    pending = ""
    usage = None
    completed = False
    async for event in adapter.stream_chat(request):
        if isinstance(event, TextDelta):
            pending = (pending + event.delta).replace(key, "[redacted]")
            while pending:
                if key.startswith(pending):
                    break
                print(pending[0], end="", flush=True)
                pending = pending[1:]
        elif isinstance(event, UsageEvent):
            usage = event.usage
        elif isinstance(event, MessageEnd):
            print(f"{pending}\nUsage: {usage}\nFinish reason: {event.finish_reason}")
            completed = True
        elif isinstance(event, ErrorEvent):
            print(f"\nError ({event.error.code}): {event.error.message}")
            return 1
    return 0 if completed else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("deployment", nargs="?", default="gpt-6.2-astra")
    raise SystemExit(asyncio.run(smoke(parser.parse_args().deployment)))
