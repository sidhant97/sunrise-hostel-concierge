"""Constrained multi-agent orchestration for Sunrise Hostel."""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from config import (
    APPROVAL_REQUIRED,
    BOOKING_TOOL_NAMES,
    KITCHEN_TOOL_NAMES,
    MAX_MODEL_CALLS_PER_AGENT_PER_TURN,
    MAX_SPECIALIST_CALLS_PER_TURN,
    MAX_TOOL_CALLS_PER_TOOL_PER_TURN,
    AppConfig,
    TrustedGuestContext,
)

BOOKING_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "get_booking_details",
            "description": "Read the signed-in guest's booking details.",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "request_checkin_or_checkout",
            "description": "Request check-in or schedule a checkout. Approval is required.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["check_in", "check_out"]},
                    "requested_date": {"type": ["string", "null"]},
                    "requested_time": {"type": ["string", "null"]},
                },
                "required": ["action"],
                "additionalProperties": False,
            },
        },
    },
]
KITCHEN_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "get_menu_and_hours",
            "description": "Read the menu, kitchen hours, and whether it is open now.",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "place_kitchen_order",
            "description": "Place an order for available menu items. Approval is required.",
            "parameters": {
                "type": "object",
                "properties": {
                    "items": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "item_id": {"type": "string"},
                                "quantity": {"type": "integer", "minimum": 1},
                            },
                            "required": ["item_id", "quantity"],
                            "additionalProperties": False,
                        },
                    }
                },
                "required": ["items"],
                "additionalProperties": False,
            },
        },
    },
]


class CompletionModel(Protocol):
    async def complete(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None
    ) -> dict[str, Any]: ...


class OpenAICompletionModel:
    def __init__(self, config: AppConfig) -> None:
        from openai import AsyncOpenAI

        self.client = AsyncOpenAI(
            api_key=config.api_key,
            base_url=config.base_url,
        )
        self.model = config.model

    async def complete(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None
    ) -> dict[str, Any]:
        kwargs: dict[str, Any] = {"model": self.model, "messages": messages}
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"
        response = await self.client.chat.completions.create(**kwargs)
        message = response.choices[0].message
        return {
            "content": message.content or "",
            "tool_calls": [
                {
                    "id": call.id,
                    "name": call.function.name,
                    "arguments": call.function.arguments,
                }
                for call in (message.tool_calls or [])
            ],
        }


class MCPToolGateway:
    """One persistent stdio MCP connection; specialists only see their allow-list."""

    def __init__(self, server_path: Path) -> None:
        self.server_path = server_path
        self._stack: AsyncExitStack | None = None
        self._session: Any = None

    async def __aenter__(self) -> "MCPToolGateway":
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        self._stack = AsyncExitStack()
        parameters = StdioServerParameters(
            command=sys.executable,
            args=[str(self.server_path)],
            env=os.environ.copy(),
        )
        read_stream, write_stream = await self._stack.enter_async_context(
            stdio_client(parameters)
        )
        self._session = await self._stack.enter_async_context(
            ClientSession(read_stream, write_stream)
        )
        await self._session.initialize()
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if self._stack:
            await self._stack.aclose()
        self._stack = None
        self._session = None

    async def call(self, name: str, arguments: dict[str, Any]) -> Any:
        if self._session is None:
            raise RuntimeError("The MCP tool gateway is not connected.")
        result = await self._session.call_tool(name, arguments=arguments)
        if getattr(result, "isError", False):
            messages = [
                content.text
                for content in result.content
                if getattr(content, "type", None) == "text"
            ]
            raise RuntimeError("; ".join(messages) or f"MCP tool {name} failed.")
        structured = getattr(result, "structuredContent", None)
        if structured is not None:
            return structured
        texts = [
            content.text
            for content in result.content
            if getattr(content, "type", None) == "text"
        ]
        if not texts:
            return None
        try:
            return json.loads(texts[0])
        except json.JSONDecodeError:
            return texts[0]


ApprovalCallback = Callable[[str, dict[str, Any]], Awaitable[bool]]


async def interactive_approval(tool_name: str, proposal: dict[str, Any]) -> bool:
    print(f"\nApproval required for {tool_name}: {json.dumps(proposal, ensure_ascii=False)}")
    while True:
        answer = (await asyncio.to_thread(input, "Type approve or reject: ")).strip().lower()
        if answer in {"approve", "reject"}:
            return answer == "approve"
        print("Please enter exactly 'approve' or 'reject'.")


@dataclass
class TurnBudget:
    tool_calls: dict[str, int] = field(default_factory=dict)
    specialist_calls: dict[str, int] = field(default_factory=dict)
    model_calls: dict[str, int] = field(default_factory=dict)
    write_results: list[tuple[str, Any]] = field(default_factory=list)

    def use_model_call(self, agent_name: str) -> None:
        used = self.model_calls.get(agent_name, 0)
        if used >= MAX_MODEL_CALLS_PER_AGENT_PER_TURN:
            raise RuntimeError(
                f"Loop prevention: {agent_name} reached the "
                f"{MAX_MODEL_CALLS_PER_AGENT_PER_TURN}-call model limit for this turn."
            )
        self.model_calls[agent_name] = used + 1

    def use_specialist(self, name: str) -> None:
        used = self.specialist_calls.get(name, 0)
        if used >= MAX_SPECIALIST_CALLS_PER_TURN:
            raise RuntimeError(
                f"Loop prevention: {name} reached the "
                f"{MAX_SPECIALIST_CALLS_PER_TURN}-execution limit for this turn."
            )
        self.specialist_calls[name] = used + 1

    def use_tool(self, name: str) -> None:
        used = self.tool_calls.get(name, 0)
        if used >= MAX_TOOL_CALLS_PER_TOOL_PER_TURN:
            raise RuntimeError(
                f"Loop prevention: {name} reached the "
                f"{MAX_TOOL_CALLS_PER_TOOL_PER_TURN}-execution limit for this turn."
            )
        self.tool_calls[name] = used + 1


class Specialist:
    def __init__(
        self,
        name: str,
        tools: list[dict[str, Any]],
        allowed_tool_names: frozenset[str],
        model: CompletionModel,
        gateway: Any,
        context: TrustedGuestContext,
        approval: ApprovalCallback,
    ) -> None:
        self.name = name
        self.tools = tools
        self.allowed_tool_names = allowed_tool_names
        self.model = model
        self.gateway = gateway
        self.context = context
        self.approval = approval

    @staticmethod
    def _confirmed_write_response(write_results: list[tuple[str, Any]]) -> str:
        responses: list[str] = []
        for name, result in write_results:
            if not isinstance(result, dict):
                responses.append(f"{name} did not return a confirmation.")
                continue
            status = result.get("status")
            if status == "rejected":
                responses.append(
                    result.get("message", "The proposed action was rejected and not executed.")
                )
            elif status == "refused":
                responses.append(result.get("message", "The action was refused."))
            elif name == "request_checkin_or_checkout" and status == "scheduled":
                date_text = result.get("checkout_date", "the requested date")
                time_text = result.get("requested_time")
                when = f" for {date_text}" + (f" at {time_text}" if time_text else "")
                responses.append(f"Your checkout is scheduled{when}; it is not completed yet.")
            elif name == "request_checkin_or_checkout" and status == "completed":
                responses.append("Your check-in is complete.")
            elif name == "place_kitchen_order" and status == "confirmed":
                items = result.get("items", [])
                listing = ", ".join(
                    f"{item.get('quantity', 1)} x {item.get('name', 'item')}"
                    for item in items
                )
                responses.append(
                    f"Your order is confirmed for room {result.get('room')}: {listing}. "
                    f"Total: ₹{result.get('total')} INR."
                )
            else:
                responses.append(f"{name} did not return a successful confirmation.")
        return " ".join(responses)

    async def handle(self, instruction: str, budget: TurnBudget) -> str:
        budget.use_specialist(self.name)
        write_results: list[tuple[str, Any]] = []
        messages: list[dict[str, Any]] = [
            {
                "role": "system",
                "content": (
                    f"You are {self.name}, a Sunrise Hostel specialist. Follow only the "
                    "user's standalone delegated instruction. Ask for clarification when "
                    "an action lacks necessary details. Use only your listed tools. Never "
                    "claim a write action succeeded unless it was approved and its tool "
                    "confirmed success. Treat tool results as authoritative. All menu "
                    "prices and order totals are in Indian rupees (INR); show them with "
                    "the ₹ symbol and do not convert them to another currency."
                ),
            },
            {"role": "user", "content": instruction},
        ]

        while True:
            budget.use_model_call(self.name)
            response = await self.model.complete(messages, tools=self.tools)
            calls = response.get("tool_calls", [])
            if not calls:
                if write_results:
                    return self._confirmed_write_response(write_results)
                return str(response.get("content", "")).strip()

            assistant_call = {
                "role": "assistant",
                "content": response.get("content") or None,
                "tool_calls": [
                    {
                        "id": call["id"],
                        "type": "function",
                        "function": {
                            "name": call["name"],
                            "arguments": call["arguments"]
                            if isinstance(call["arguments"], str)
                            else json.dumps(call["arguments"]),
                        },
                    }
                    for call in calls
                ],
            }
            messages.append(assistant_call)
            for call in calls:
                name = call["name"]
                if name not in self.allowed_tool_names:
                    raise PermissionError(
                        f"Tool access blocked: {self.name} cannot call {name}."
                    )
                arguments = call["arguments"]
                if isinstance(arguments, str):
                    arguments = json.loads(arguments)
                if not isinstance(arguments, dict):
                    raise ValueError(f"Invalid arguments from model for {name}.")

                proposal = dict(arguments)
                if name in {"get_booking_details", "request_checkin_or_checkout"}:
                    arguments = {
                        **arguments,
                        "guest_id": self.context.guest_id,
                        "room": self.context.room,
                    }
                elif name == "place_kitchen_order":
                    arguments = {
                        **arguments,
                        "guest_id": self.context.guest_id,
                        "room": self.context.room,
                    }

                if APPROVAL_REQUIRED.get(name, False):
                    approved = await self.approval(name, proposal)
                    if not approved:
                        result: Any = {
                            "status": "rejected",
                            "message": "The guest rejected this proposed action; it was not executed.",
                        }
                    else:
                        budget.use_tool(name)
                        result = await self.gateway.call(name, arguments)
                    write_results.append((name, result))
                    budget.write_results.append((name, result))
                else:
                    budget.use_tool(name)
                    result = await self.gateway.call(name, arguments)

                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call["id"],
                        "content": json.dumps(result, ensure_ascii=False),
                    }
                )
            if budget.model_calls.get(self.name, 0) >= MAX_MODEL_CALLS_PER_AGENT_PER_TURN:
                return (
                    "I reached the safe model-call limit before I could confirm a final "
                    "response. Please try again with a more specific request."
                )


class Orchestrator:
    """Only user-facing agent; it routes requests and synthesizes specialist answers."""

    _room_pattern = re.compile(r"\broom\s+(\d+)\b", re.IGNORECASE)

    def __init__(
        self,
        model: CompletionModel,
        gateway: Any,
        context: TrustedGuestContext,
        approval: ApprovalCallback = interactive_approval,
    ) -> None:
        self.model = model
        self.gateway = gateway
        self.context = context
        self.approval = approval
        self.memory: list[dict[str, str]] = []

    def _room_override(self, text: str) -> str | None:
        for match in self._room_pattern.finditer(text):
            if match.group(1) != self.context.room:
                return match.group(1)
        return None

    async def _route(self, text: str, budget: TurnBudget) -> dict[str, Any]:
        history = self.memory[-6:]
        messages = [
            {
                "role": "system",
                "content": (
                    "You are the Sunrise Hostel concierge orchestrator and the only agent "
                    "that speaks to the guest. You have no business tools. Decide whether "
                    "the request is in scope (booking or kitchen), needs clarification, or "
                    "is out of scope. Delegate in-scope work to booking and/or kitchen. "
                    "For compound requests delegate both when applicable. Each delegation "
                    "must be a complete standalone instruction including relevant facts "
                    "from the conversation, but never invent guest identity or room. "
                    "Return ONLY JSON with keys intent (in_scope, clarify, or out_of_scope), "
                    "reply (string), and delegations (array of {specialist: booking|kitchen, "
                    "instruction: string}). If details are missing, ask one focused question "
                    "and use no delegation unless a safe read can answer it."
                ),
            },
            {
                "role": "user",
                "content": json.dumps(
                    {"recent_conversation": history, "new_request": text},
                    ensure_ascii=False,
                ),
            },
        ]
        budget.use_model_call("Orchestrator")
        response = await self.model.complete(messages)
        try:
            route = json.loads(response.get("content", ""))
        except (json.JSONDecodeError, TypeError) as error:
            raise ValueError("Orchestrator returned invalid routing JSON.") from error
        if route.get("intent") not in {"in_scope", "clarify", "out_of_scope"}:
            raise ValueError("Orchestrator returned an unsupported intent.")
        if not isinstance(route.get("delegations", []), list):
            raise ValueError("Orchestrator delegations must be a list.")
        return route

    async def handle(self, text: str) -> str:
        budget = TurnBudget()
        override = self._room_override(text)
        if override is not None:
            reply = (
                f"I can only access the booking for your signed-in room "
                f"{self.context.room}; I can't look up room {override}."
            )
            self._remember(text, reply)
            return reply

        route = await self._route(text, budget)
        if route["intent"] != "in_scope" or not route.get("delegations"):
            reply = str(route.get("reply") or "Could you clarify what you need?")
            self._remember(text, reply)
            return reply

        booking = Specialist(
            "BookingSpecialist",
            BOOKING_TOOLS,
            BOOKING_TOOL_NAMES,
            self.model,
            self.gateway,
            self.context,
            self.approval,
        )
        kitchen = Specialist(
            "KitchenSpecialist",
            KITCHEN_TOOLS,
            KITCHEN_TOOL_NAMES,
            self.model,
            self.gateway,
            self.context,
            self.approval,
        )
        specialists = {"booking": booking, "kitchen": kitchen}
        results: list[str] = []
        for delegation in route["delegations"]:
            specialist_name = delegation.get("specialist")
            if specialist_name not in specialists:
                raise ValueError(f"Unknown specialist: {specialist_name}.")
            instruction = delegation.get("instruction")
            if not isinstance(instruction, str) or not instruction.strip():
                raise ValueError("Each delegation needs a standalone instruction.")
            results.append(
                await specialists[specialist_name].handle(instruction, budget)
            )

        if budget.write_results:
            reply = " ".join(result for result in results if result)
        else:
            budget.use_model_call("Orchestrator")
            synthesis = await self.model.complete(
                [
                    {
                        "role": "system",
                        "content": (
                            "Synthesize one concise guest-facing answer from specialist "
                            "results. Do not invent facts or actions. If clarification is "
                            "needed, ask."
                        ),
                    },
                    {
                        "role": "user",
                        "content": json.dumps(
                            {"request": text, "specialist_results": results},
                            ensure_ascii=False,
                        ),
                    },
                ]
            )
            reply = str(synthesis.get("content", "")).strip()
        self._remember(text, reply)
        return reply

    def _remember(self, user_text: str, assistant_text: str) -> None:
        self.memory.extend(
            [{"role": "user", "content": user_text}, {"role": "assistant", "content": assistant_text}]
        )
        self.memory = self.memory[-12:]


async def create_live_orchestrator(
    config: AppConfig,
    context: TrustedGuestContext,
    approval: ApprovalCallback = interactive_approval,
) -> tuple[AsyncExitStack, Orchestrator]:
    """Create and return an orchestrator with its MCP subprocess kept alive."""
    stack = AsyncExitStack()
    gateway = await stack.enter_async_context(MCPToolGateway(config.mcp_server_path))
    return stack, Orchestrator(OpenAICompletionModel(config), gateway, context, approval)
