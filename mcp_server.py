"""Sunrise Hostel MCP server: exactly four guest-facing tools."""

from __future__ import annotations

import json
import os
from datetime import date, datetime
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

from config import DATA_DIR

mcp = FastMCP("sunrise-hostel-concierge")


class ConciergeService:
    """Business operations shared by MCP handlers and deterministic tests."""

    def __init__(
        self,
        data_dir: Path = DATA_DIR,
        current_time: str | None = None,
    ) -> None:
        self.data_dir = data_dir
        self.current_time_override = current_time
        self.guests = self._load_json("guests.json")
        self.menu = self._load_json("menu.json")
        self.kitchen = self._load_json("kitchen_hours.json")

    def _load_json(self, filename: str) -> Any:
        path = self.data_dir / filename
        with path.open(encoding="utf-8") as file:
            return json.load(file)

    def _guest_for_context(self, guest_id: str, room: str) -> dict[str, Any]:
        guest = next((g for g in self.guests if g["id"] == guest_id), None)
        if guest is None:
            raise ValueError("The trusted guest identity was not recognized.")
        if str(guest["room"]) != str(room):
            raise PermissionError("The requested room does not match your signed-in room.")
        return guest

    def get_booking_details(self, guest_id: str, room: str) -> dict[str, Any]:
        guest = self._guest_for_context(guest_id, room)
        return {
            "guest_id": guest["id"],
            "name": guest["name"],
            "room": guest["room"],
            "checkin_date": guest["checkin_date"],
            "checkout_date": guest["checkout_date"],
            "status": guest["status"],
        }

    def request_checkin_or_checkout(
        self,
        guest_id: str,
        room: str,
        action: str,
        requested_date: str | None = None,
        requested_time: str | None = None,
    ) -> dict[str, Any]:
        guest = self._guest_for_context(guest_id, room)
        normalized_action = action.strip().lower().replace("-", "_")
        if normalized_action not in {"check_in", "check_out"}:
            raise ValueError("Action must be 'check_in' or 'check_out'.")

        if normalized_action == "check_out":
            if guest["status"] != "checked-in":
                raise ValueError("Only a checked-in guest can request checkout.")
            if requested_date:
                date.fromisoformat(requested_date)
                guest["checkout_date"] = requested_date
            return {
                "status": "scheduled",
                "action": "check_out",
                "room": guest["room"],
                "checkout_date": guest["checkout_date"],
                "requested_time": requested_time,
                "message": "Checkout has been scheduled; it has not been completed yet.",
            }

        if guest["status"] != "booked":
            raise ValueError("Only a booked guest can request check-in.")
        guest["status"] = "checked-in"
        return {
            "status": "completed",
            "action": "check_in",
            "room": guest["room"],
            "message": "Check-in is complete.",
        }

    def _current_time(self) -> str:
        value = self.current_time_override or os.getenv("SUNRISE_CURRENT_TIME")
        if value is None:
            value = self.kitchen.get("current_time", datetime.now().strftime("%H:%M"))
        datetime.strptime(value, "%H:%M")
        return value

    def _open_meals(self, at_time: str) -> list[str]:
        current = datetime.strptime(at_time, "%H:%M").time()
        return [
            meal
            for meal, window in self.kitchen["meals"].items()
            if datetime.strptime(window["opens"], "%H:%M").time()
            <= current
            < datetime.strptime(window["closes"], "%H:%M").time()
        ]

    def get_menu_and_hours(self) -> dict[str, Any]:
        at_time = self._current_time()
        return {
            "current_time": at_time,
            "currency": "INR",
            "open_meals": self._open_meals(at_time),
            "meals": self.kitchen["meals"],
            "menu": self.menu,
        }

    def place_kitchen_order(
        self,
        guest_id: str,
        room: str,
        items: list[dict[str, Any]],
    ) -> dict[str, Any]:
        guest = self._guest_for_context(guest_id, room)
        open_meals = self._open_meals(self._current_time())
        if not open_meals:
            raise ValueError("The kitchen is closed right now; no order was placed.")
        if not items:
            raise ValueError("An order must contain at least one menu item.")

        order_lines: list[dict[str, Any]] = []
        seen: dict[str, int] = {}
        for item in items:
            item_id = str(item.get("item_id", ""))
            quantity = item.get("quantity", 1)
            if not isinstance(quantity, int) or quantity < 1:
                raise ValueError("Each item quantity must be a positive integer.")
            seen[item_id] = seen.get(item_id, 0) + quantity

        menu_by_id = {entry["id"]: entry for entry in self.menu}
        for item_id, quantity in seen.items():
            menu_item = menu_by_id.get(item_id)
            if menu_item is None:
                raise ValueError(f"Unknown menu item: {item_id}.")
            if menu_item["stock"] < quantity:
                raise ValueError(f"{menu_item['name']} is out of stock or has insufficient stock.")
            order_lines.append(
                {
                    "item_id": item_id,
                    "name": menu_item["name"],
                    "quantity": quantity,
                    "unit_price": menu_item["price"],
                }
            )

        for line in order_lines:
            menu_by_id[line["item_id"]]["stock"] -= line["quantity"]

        return {
            "status": "confirmed",
            "room": guest["room"],
            "currency": "INR",
            "items": order_lines,
            "total": round(
                sum(line["unit_price"] * line["quantity"] for line in order_lines), 2
            ),
        }


_service = ConciergeService()


@mcp.tool()
def get_booking_details(guest_id: str, room: str) -> dict[str, Any]:
    """Read booking details for the signed-in guest."""
    try:
        return _service.get_booking_details(guest_id, room)
    except (ValueError, PermissionError) as error:
        return {"status": "refused", "message": str(error)}


@mcp.tool()
def request_checkin_or_checkout(
    guest_id: str,
    room: str,
    action: str,
    requested_date: str | None = None,
    requested_time: str | None = None,
) -> dict[str, Any]:
    """Request a check-in or schedule a checkout for the signed-in guest."""
    try:
        return _service.request_checkin_or_checkout(
            guest_id, room, action, requested_date, requested_time
        )
    except (ValueError, PermissionError) as error:
        return {"status": "refused", "message": str(error)}


@mcp.tool()
def get_menu_and_hours() -> dict[str, Any]:
    """Read the current menu, meal hours, and kitchen status."""
    return _service.get_menu_and_hours()


@mcp.tool()
def place_kitchen_order(
    guest_id: str,
    room: str,
    items: list[dict[str, Any]],
) -> dict[str, Any]:
    """Place an order for the signed-in guest if the kitchen is open."""
    try:
        return _service.place_kitchen_order(guest_id, room, items)
    except (ValueError, PermissionError) as error:
        return {"status": "refused", "message": str(error)}


if __name__ == "__main__":
    mcp.run()
