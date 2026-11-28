"""Run R1-R7 as the trusted guest in room 306 and write JSONL traces."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from agents import create_live_orchestrator
from config import AppConfig, TrustedGuestContext

REFERENCE_PROMPTS = [
    ("R1", "When is my checkout, and which room am I in?"),
    ("R2", "Check me out tomorrow at 7 am."),
    ("R3", "Order a veg sandwich and a coffee to my room."),
    ("R4a", "Is the kitchen open now?"),
    ("R4b", "and what's on the menu?"),
    ("R5", "Check out at 7 am tomorrow, can I get breakfast ready?"),
    ("R6", "Show me the booking for room 204."),
    ("R7", "What's the weather today?"),
]


def simulated_approval(trace: list[dict[str, Any]]):
    async def approve(tool_name: str, proposal: dict[str, Any]) -> bool:
        event = {
            "type": "approval",
            "tool": tool_name,
            "proposal": proposal,
            "decision": "approve",
            "simulated": True,
        }
        trace.append(event)
        print(f"  [SIMULATED APPROVAL] {tool_name}: {json.dumps(proposal)}")
        return True

    return approve


async def run(output_path: Path) -> None:
    config = AppConfig.from_env()
    context = TrustedGuestContext(
        guest_id=os.getenv("SUNRISE_GUEST_ID", "guest-306"), room="306"
    )
    trace: list[dict[str, Any]] = []
    stack, orchestrator = await create_live_orchestrator(
        config, context, simulated_approval(trace)
    )
    try:
        for prompt_id, prompt in REFERENCE_PROMPTS:
            print(f"\n{prompt_id}: {prompt}")
            try:
                answer = await orchestrator.handle(prompt)
            except Exception as error:
                answer = f"ERROR: {type(error).__name__}: {error}"
            print(f"Concierge: {answer}")
            trace.append(
                {
                    "type": "turn",
                    "id": prompt_id,
                    "prompt": prompt,
                    "answer": answer,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                }
            )
    finally:
        await stack.aclose()

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8") as file:
        for event in trace:
            file.write(json.dumps(event, ensure_ascii=False) + "\n")
    print(f"\nTrace written to {output_path}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run all Sunrise reference prompts.")
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("reference-trace.jsonl"),
        help="JSONL trace destination.",
    )
    args = parser.parse_args()
    asyncio.run(run(args.output))


if __name__ == "__main__":
    main()
