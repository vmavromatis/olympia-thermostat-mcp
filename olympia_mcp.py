#!/usr/bin/env python3
"""MCP server (stdio) for Olympia Electronics Wi-Fi thermostats.

Tools: status, set_temperature, set_mode, set_boiler. Built on olympia.py.
Credentials come only from OLYMPIA_EMAIL and OLYMPIA_PASSWORD and are never
returned, printed or logged. Optional OLYMPIA_DEVICE picks a default device
(id or name) when the account has several. Standard library only.
"""
import json
import os
import sys

import olympia

PROTOCOL_VERSION = "2025-06-18"
DEVICE_ARG = {
    "type": "string",
    "description": (
        "Thermostat id (e.g. \"123\") or exact name as shown by status. Omit it when the account has one "
        "thermostat or OLYMPIA_DEVICE is set; with several thermostats and no default the call fails and "
        "lists the ids."
    ),
}
SETTER_ANNOTATIONS = {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True}

TOOLS = [
    {
        "name": "status",
        "description": (
            "Read the current state of the thermostat(s) without changing anything. Use it first to learn the "
            "device id/name, and before or after any set_* call to confirm the result. Returns a JSON list with "
            "one object per thermostat (only the chosen one if device is given or OLYMPIA_DEVICE is set): id, "
            "name, model, online, mode (heat/off), temperature (room °C), setpoint (target °C), burner_on "
            "(boiler is firing right now), boiler_on (hot-water output), rssi, firmware."
        ),
        "inputSchema": {"type": "object", "properties": {"device": DEVICE_ARG}},
        "annotations": {"title": "Thermostat status", "readOnlyHint": True, "openWorldHint": True},
    },
    {
        "name": "set_temperature",
        "description": (
            "Change only the target room temperature (setpoint). Use it to make the room warmer or cooler. It "
            "does not switch heating on or off: if status shows mode off, also call set_mode with heat, and use "
            "set_mode off (not a low setpoint) to stop heating. Mode and hot-water boiler settings are kept. "
            "Returns the thermostat's state after the change, in the same shape as one status entry."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "celsius": {
                    "type": "number",
                    "minimum": 5,
                    "maximum": 30,
                    "description": "New target temperature in °C, 5 to 30; decimals such as 21.5 are allowed.",
                },
                "device": DEVICE_ARG,
            },
            "required": ["celsius"],
        },
        "annotations": {"title": "Set target temperature", **SETTER_ANNOTATIONS},
    },
    {
        "name": "set_mode",
        "description": (
            "Switch space heating on (heat) or off. Use it to start or stop heating; the boiler then fires "
            "whenever the room is below the setpoint. It does not change the setpoint (use set_temperature) or "
            "the hot-water output (use set_boiler). Returns the thermostat's state after the change, in the "
            "same shape as one status entry."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "mode": {
                    "type": "string",
                    "enum": ["heat", "off"],
                    "description": "heat turns space heating on, off turns it off.",
                },
                "device": DEVICE_ARG,
            },
            "required": ["mode"],
        },
        "annotations": {"title": "Heating on/off", **SETTER_ANNOTATIONS},
    },
    {
        "name": "set_boiler",
        "description": (
            "Switch the thermostat's domestic hot-water boiler output on or off. Use it only when the user asks "
            "about hot water; it has no effect on room heating (use set_mode and set_temperature for that). "
            "Setpoint and heating mode are kept. Returns the thermostat's state after the change, in the same "
            "shape as one status entry."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "on": {"type": "boolean", "description": "true turns the hot-water output on, false turns it off."},
                "device": DEVICE_ARG,
            },
            "required": ["on"],
        },
        "annotations": {"title": "Hot-water boiler on/off", **SETTER_ANNOTATIONS},
    },
]


class ToolError(Exception):
    pass


def _device(args):
    return args.get("device") or os.environ.get("OLYMPIA_DEVICE") or None


def call_tool(name, args):
    """Run one tool; returns a JSON-able result. Raises ToolError on bad input or API errors."""
    if name == "status":
        change = None
    elif name == "set_temperature":
        try:
            celsius = float(args["celsius"])
        except (KeyError, TypeError, ValueError):
            raise ToolError("celsius must be a number") from None
        if not 5.0 <= celsius <= 30.0:
            raise ToolError("celsius must be between 5 and 30")
        change = {"setpoint": celsius}
    elif name == "set_mode":
        if args.get("mode") not in ("heat", "off"):
            raise ToolError("mode must be heat or off")
        change = {"turn_on": args["mode"] == "heat"}
    elif name == "set_boiler":
        if not isinstance(args.get("on"), bool):
            raise ToolError("on must be true or false")
        change = {"boiler_on": args["on"]}
    else:
        raise ToolError(f"unknown tool {name!r}")

    try:
        token = olympia.login()
        devices = olympia.thermostats(token)
        wanted = _device(args)
        if change is None:
            chosen = [olympia.pick(devices, wanted)] if wanted else devices
            return [olympia.summary(d) for d in chosen]
        dev = olympia.pick(devices, wanted)
        payload = olympia.build_settings(dev, **change)
        olympia._request("PUT", f"/thermostats/{dev.get('id')}/settings/", token=token, form=payload)
        return olympia.summary(olympia.pick(olympia.thermostats(token), dev.get("id")))
    except olympia.ApiError as err:
        raise ToolError(str(err)) from None


def handle(msg):
    """Handle one JSON-RPC message; returns a response dict, or None for notifications."""
    method, mid = msg.get("method"), msg.get("id")
    if mid is None:
        return None  # notification (e.g. notifications/initialized)

    def ok(result):
        return {"jsonrpc": "2.0", "id": mid, "result": result}

    if method == "initialize":
        return ok({
            "protocolVersion": (msg.get("params") or {}).get("protocolVersion") or PROTOCOL_VERSION,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "olympia-thermostat", "version": "0.1.0"},
        })
    if method == "ping":
        return ok({})
    if method == "tools/list":
        return ok({"tools": TOOLS})
    if method == "tools/call":
        params = msg.get("params") or {}
        try:
            result = call_tool(params.get("name"), params.get("arguments") or {})
            text, is_error = json.dumps(result, indent=2, ensure_ascii=False), False
        except ToolError as err:
            text, is_error = f"error: {err}", True
        return ok({"content": [{"type": "text", "text": text}], "isError": is_error})
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"method not found: {method}"}}


def main(stdin=sys.stdin, stdout=sys.stdout):
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
        else:
            resp = handle(msg) if isinstance(msg, dict) else {
                "jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "invalid request"}}
        if resp is not None:
            stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
