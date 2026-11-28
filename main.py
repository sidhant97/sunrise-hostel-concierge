"""Interactive Sunrise Hostel concierge CLI."""

from __future__ import annotations

import argparse
import asyncio
import os

from agents import create_live_orchestrator
from config import AppConfig, TrustedGuestContext


async def run_cli() -> None:
    config = AppConfig.from_env()
    context = TrustedGuestContext(
        guest_id=os.getenv("SUNRISE_GUEST_ID", "guest-306"),
        room=os.getenv("SUNRISE_ROOM", "306"),
    )
    stack, orchestrator = await create_live_orchestrator(config, context)
    try:
        print("Sunrise Hostel Concierge. Type 'quit' to exit.")
        while True:
            try:
                text = await asyncio.to_thread(input, "\nYou: ")
            except EOFError:
                break
            if text.strip().lower() in {"quit", "exit"}:
                break
            try:
                print(f"Concierge: {await orchestrator.handle(text)}")
            except (RuntimeError, ValueError, PermissionError) as error:
                print(f"Concierge: I couldn't safely complete that request: {error}")
    finally:
        await stack.aclose()


def main() -> None:
    parser = argparse.ArgumentParser(description="Sunrise Hostel concierge")
    parser.add_argument("--check-config", action="store_true", help="Validate environment and exit.")
    args = parser.parse_args()
    if args.check_config:
        AppConfig.from_env()
        print("Configuration is valid.")
        return
    asyncio.run(run_cli())


if __name__ == "__main__":
    main()
