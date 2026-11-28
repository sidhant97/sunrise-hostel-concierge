"""Runtime configuration for the Sunrise Hostel concierge."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent
DATA_DIR = ROOT_DIR / "data"

APPROVAL_REQUIRED = {
    "request_checkin_or_checkout": True,
    "place_kitchen_order": True,
}

BOOKING_TOOL_NAMES = frozenset(
    {"get_booking_details", "request_checkin_or_checkout"}
)
KITCHEN_TOOL_NAMES = frozenset({"get_menu_and_hours", "place_kitchen_order"})
TOOL_NAMES = BOOKING_TOOL_NAMES | KITCHEN_TOOL_NAMES

MAX_MODEL_CALLS_PER_AGENT_PER_TURN = int(
    os.getenv("SUNRISE_MAX_MODEL_CALLS_PER_AGENT_PER_TURN", "4")
)
MAX_TOOL_CALLS_PER_TOOL_PER_TURN = int(
    os.getenv("SUNRISE_MAX_TOOL_CALLS_PER_TOOL_PER_TURN", "1")
)
MAX_SPECIALIST_CALLS_PER_TURN = int(
    os.getenv("SUNRISE_MAX_SPECIALIST_CALLS_PER_TURN", "1")
)


@dataclass(frozen=True)
class TrustedGuestContext:
    """Identity supplied by the application, never by an LLM tool call."""

    guest_id: str
    room: str


@dataclass(frozen=True)
class AppConfig:
    api_key: str
    model: str
    base_url: str | None
    mcp_server_path: Path = ROOT_DIR / "mcp_server.py"

    @classmethod
    def from_env(cls) -> "AppConfig":
        api_key = os.getenv("OPENAI_API_KEY") or os.getenv("GROQ_API_KEY")
        if not api_key:
            raise RuntimeError(
                "Set OPENAI_API_KEY or GROQ_API_KEY before starting the CLI."
            )
        return cls(
            api_key=api_key,
            model=os.getenv("SUNRISE_MODEL", "gpt-4o-mini"),
            base_url=os.getenv("OPENAI_BASE_URL") or (
                "https://api.groq.com/openai/v1"
                if os.getenv("GROQ_API_KEY") and not os.getenv("OPENAI_API_KEY")
                else None
            ),
        )
