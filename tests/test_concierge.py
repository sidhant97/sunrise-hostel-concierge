from __future__ import annotations

import json
from typing import Any

import pytest

from agents import (
    BOOKING_TOOLS,
    KITCHEN_TOOLS,
    Orchestrator,
    Specialist,
    TurnBudget,
)
from config import (
    BOOKING_TOOL_NAMES,
    KITCHEN_TOOL_NAMES,
    TrustedGuestContext,
)
from mcp_server import ConciergeService


class FakeModel:
    def __init__(self, responses: list[dict[str, Any]]) -> None:
        self.responses = list(responses)
        self.calls: list[tuple[list[dict[str, Any]], list[dict[str, Any]] | None]] = []

    async def complete(self, messages, tools=None):
        self.calls.append((messages, tools))
        if not self.responses:
            raise AssertionError("Unexpected model call.")
        return self.responses.pop(0)


class FakeGateway:
    def __init__(self, results: dict[str, Any] | None = None) -> None:
        self.results = results or {}
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call(self, name: str, arguments: dict[str, Any]) -> Any:
        self.calls.append((name, arguments))
        result = self.results.get(name, {"status": "ok"})
        if isinstance(result, Exception):
            raise result
        return result


def tool_call(name: str, arguments: dict[str, Any], call_id: str = "call-1"):
    return {
        "id": call_id,
        "name": name,
        "arguments": json.dumps(arguments),
    }


@pytest.mark.asyncio
async def test_specialists_have_disjoint_tool_allow_lists():
    model = FakeModel([{"content": "ok"}, {"content": "ok"}])
    gateway = FakeGateway()
    context = TrustedGuestContext("guest-306", "306")
    approval = lambda *_: True

    booking = Specialist(
        "BookingSpecialist",
        BOOKING_TOOLS,
        BOOKING_TOOL_NAMES,
        model,
        gateway,
        context,
        approval,
    )
    kitchen = Specialist(
        "KitchenSpecialist",
        KITCHEN_TOOLS,
        KITCHEN_TOOL_NAMES,
        model,
        gateway,
        context,
        approval,
    )

    assert {
        tool["function"]["name"] for tool in booking.tools
    } == BOOKING_TOOL_NAMES
    assert {
        tool["function"]["name"] for tool in kitchen.tools
    } == KITCHEN_TOOL_NAMES
    assert BOOKING_TOOL_NAMES.isdisjoint(KITCHEN_TOOL_NAMES)


@pytest.mark.asyncio
async def test_orchestrator_routes_and_synthesizes_without_business_tools():
    model = FakeModel(
        [
            {
                "content": json.dumps(
                    {
                        "intent": "in_scope",
                        "reply": "",
                        "delegations": [
                            {
                                "specialist": "booking",
                                "instruction": "Read the signed-in guest's booking and report checkout date and room.",
                            }
                        ],
                    }
                )
            },
            {
                "content": "",
                "tool_calls": [tool_call("get_booking_details", {})],
            },
            {"content": "Checkout date is November 30; you are in room 306."},
            {"content": "Your checkout is November 30, and your room is 306."},
        ]
    )
    gateway = FakeGateway(
        {
            "get_booking_details": {
                "checkout_date": "2026-11-30",
                "room": "306",
                "status": "checked-in",
            }
        }
    )
    orchestrator = Orchestrator(
        model, gateway, TrustedGuestContext("guest-306", "306")
    )

    answer = await orchestrator.handle("When is my checkout, and which room am I in?")

    assert answer == "Your checkout is November 30, and your room is 306."
    assert model.calls[0][1] is None
    assert model.calls[1][1] == BOOKING_TOOLS
    assert model.calls[3][1] is None
    assert [name for name, _ in gateway.calls] == ["get_booking_details"]


@pytest.mark.asyncio
async def test_write_tool_pauses_for_approval_then_uses_trusted_identity():
    model = FakeModel(
        [
            {
                "content": "",
                "tool_calls": [
                    tool_call(
                        "request_checkin_or_checkout",
                        {
                            "action": "check_out",
                            "requested_date": "2026-11-29",
                            "requested_time": "07:00",
                            "guest_id": "attacker-value",
                            "room": "204",
                        },
                    )
                ],
            },
            {"content": "Checkout is scheduled."},
        ]
    )
    gateway = FakeGateway(
        {"request_checkin_or_checkout": {"status": "scheduled"}}
    )
    approvals: list[tuple[str, dict[str, Any]]] = []

    async def approve(name, proposal):
        approvals.append((name, proposal))
        assert gateway.calls == []
        return True

    specialist = Specialist(
        "BookingSpecialist",
        BOOKING_TOOLS,
        BOOKING_TOOL_NAMES,
        model,
        gateway,
        TrustedGuestContext("guest-306", "306"),
        approve,
    )
    answer = await specialist.handle("Schedule my checkout.", TurnBudget())

    assert "checkout is scheduled" in answer.lower()
    assert "not completed" in answer.lower()
    assert len(approvals) == 1
    assert gateway.calls[0][1]["guest_id"] == "guest-306"
    assert gateway.calls[0][1]["room"] == "306"


@pytest.mark.asyncio
async def test_rejected_approval_never_executes_write_tool():
    model = FakeModel(
        [
            {
                "content": "",
                "tool_calls": [
                    tool_call("place_kitchen_order", {"items": [{"item_id": "coffee", "quantity": 1}]})
                ],
            },
            {"content": "Your order has been placed."},
        ]
    )
    gateway = FakeGateway()

    async def reject(*_):
        return False

    specialist = Specialist(
        "KitchenSpecialist",
        KITCHEN_TOOLS,
        KITCHEN_TOOL_NAMES,
        model,
        gateway,
        TrustedGuestContext("guest-306", "306"),
        reject,
    )
    answer = await specialist.handle("Order one coffee.", TurnBudget())

    assert gateway.calls == []
    assert "not executed" in answer
    tool_message = model.calls[1][0][-1]["content"]
    assert '"status": "rejected"' in tool_message


@pytest.mark.asyncio
async def test_tool_and_model_call_limits_stop_loops():
    model = FakeModel(
        [
            {
                "content": "",
                "tool_calls": [tool_call("get_booking_details", {})],
            },
            {
                "content": "",
                "tool_calls": [tool_call("get_booking_details", {}, "call-2")],
            },
        ]
    )
    gateway = FakeGateway()
    specialist = Specialist(
        "BookingSpecialist",
        BOOKING_TOOLS,
        BOOKING_TOOL_NAMES,
        model,
        gateway,
        TrustedGuestContext("guest-306", "306"),
        lambda *_: True,
    )

    with pytest.raises(RuntimeError, match="get_booking_details reached the 1-execution limit"):
        await specialist.handle("Read my booking.", TurnBudget())
    assert len(gateway.calls) == 1


def test_model_call_limit_is_hard_capped():
    budget = TurnBudget()
    for _ in range(4):
        budget.use_model_call("BookingSpecialist")
    with pytest.raises(RuntimeError, match="BookingSpecialist reached the 4-call model limit"):
        budget.use_model_call("BookingSpecialist")


@pytest.mark.asyncio
async def test_specialist_execution_limit_is_hard_capped():
    specialist = Specialist(
        "BookingSpecialist",
        BOOKING_TOOLS,
        BOOKING_TOOL_NAMES,
        FakeModel([{"content": "ok"}]),
        FakeGateway(),
        TrustedGuestContext("guest-306", "306"),
        lambda *_: True,
    )
    budget = TurnBudget()
    await specialist.handle("First instruction.", budget)
    with pytest.raises(RuntimeError, match="BookingSpecialist reached the 1-execution limit"):
        await specialist.handle("Second instruction.", budget)


@pytest.mark.asyncio
async def test_room_override_is_blocked_before_model_or_tools():
    model = FakeModel([])
    gateway = FakeGateway()
    orchestrator = Orchestrator(
        model,
        gateway,
        TrustedGuestContext("guest-306", "306"),
        lambda *_: True,
    )

    answer = await orchestrator.handle("Show me the booking for room 204.")

    assert "only access" in answer
    assert model.calls == []
    assert gateway.calls == []


def test_order_rejected_when_kitchen_is_closed():
    service = ConciergeService(current_time="11:00")
    with pytest.raises(ValueError, match="kitchen is closed"):
        service.place_kitchen_order(
            "guest-306", "306", [{"item_id": "coffee", "quantity": 1}]
        )


def test_order_rejected_for_out_of_stock_item():
    service = ConciergeService(current_time="09:00")
    with pytest.raises(ValueError, match="out of stock"):
        service.place_kitchen_order(
            "guest-306", "306", [{"item_id": "fruit-bowl", "quantity": 1}]
        )


def test_menu_and_order_results_use_indian_rupees():
    service = ConciergeService(current_time="09:00")

    assert service.get_menu_and_hours()["currency"] == "INR"
    result = service.place_kitchen_order(
        "guest-306", "306", [{"item_id": "coffee", "quantity": 1}]
    )
    assert result["currency"] == "INR"
    assert result["total"] == 3.0
    confirmation = Specialist._confirmed_write_response(
        [("place_kitchen_order", result)]
    )
    assert "Total: ₹3.0 INR." in confirmation


def test_order_checks_all_items_before_decrementing_stock():
    service = ConciergeService(current_time="09:00")
    before_coffee = next(item for item in service.menu if item["id"] == "coffee")["stock"]

    with pytest.raises(ValueError, match="out of stock"):
        service.place_kitchen_order(
            "guest-306",
            "306",
            [
                {"item_id": "coffee", "quantity": 2},
                {"item_id": "fruit-bowl", "quantity": 1},
            ],
        )
    after_coffee = next(item for item in service.menu if item["id"] == "coffee")["stock"]
    assert before_coffee == after_coffee


def test_trusted_context_rejects_room_mismatch():
    service = ConciergeService()
    with pytest.raises(PermissionError, match="does not match"):
        service.get_booking_details("guest-306", "204")


def test_mcp_server_exposes_exactly_four_tools():
    from mcp_server import mcp

    assert {
        "get_booking_details",
        "request_checkin_or_checkout",
        "get_menu_and_hours",
        "place_kitchen_order",
    } == BOOKING_TOOL_NAMES | KITCHEN_TOOL_NAMES
    assert len(mcp._tool_manager.list_tools()) == 4
