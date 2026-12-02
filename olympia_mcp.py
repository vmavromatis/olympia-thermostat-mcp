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
        "Thermostat id (for example \"123\") or exact name as shown by status. Optional. "
        "Resolved as this argument, otherwise the OLYMPIA_DEVICE environment variable. "
        "status with both unset returns every thermostat; either value limits it to one. "
        "set_temperature, set_mode, and set_boiler use the only thermostat when both are unset; "
        "with several thermostats and no default they fail before any write and list the ids. "
        "A name must match exactly."
    ),
}
SETTER_ANNOTATIONS = {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True}

TOOLS = [
    {
        "name": "status",
        "description": (
            "Read thermostat state and write nothing. Use status instead of set_temperature, set_mode, "
            "or set_boiler when you need mode, room temperature, setpoint, burner, or hot water and must "
            "not change them; use those three to change the setpoint, heating mode, or hot-water output. "
            "Requires OLYMPIA_EMAIL and OLYMPIA_PASSWORD, which are never returned. The server does not "
            "require the thermostat to be online. Returns a JSON array of objects — every thermostat, or "
            "one when device or OLYMPIA_DEVICE is set — each with id, name, model, online, mode (heat or off), "
            "temperature (measured room °C), setpoint (target °C), burner_on (burner firing), boiler_on "
            "(hot-water output), rssi, and firmware."
        ),
        "inputSchema": {"type": "object", "properties": {"device": DEVICE_ARG}},
        "annotations": {"title": "Thermostat status", "readOnlyHint": True, "openWorldHint": True},
    },
    {
        "name": "set_temperature",
        "description": (
            "Set only the target room temperature (setpoint). Use set_temperature instead of set_mode when "
            "heat/off should stay as it is: this does not turn heating on if mode is off, and a lower "
            "setpoint does not turn heating off — use set_mode with heat or off for that. Use set_boiler "
            "instead of set_temperature for domestic hot water; boiler_on is kept. Requires OLYMPIA_EMAIL "
            "and OLYMPIA_PASSWORD (never returned), does not require heat mode or an online thermostat, and "
            "performs a real settings write that resends the current mode and hot-water state with celsius "
            "rounded to 0.1 °C. Returns one object read back after the write, not an array: id, name, model, "
            "online, mode (heat or off), temperature (room °C), setpoint, burner_on, boiler_on, rssi, firmware."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "celsius": {
                    "type": "number",
                    "minimum": 5,
                    "maximum": 30,
                    "description": (
                        "Target setpoint in °C, not the measured room temperature. Inclusive range 5 to 30. "
                        "The write rounds it to 0.1 °C (21.5 stays 21.5; 21.54 is sent as 21.5). "
                        "Outside 5 to 30 the call errors and nothing is written."
                    ),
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
            "Turn space heating on or off. Use set_mode instead of set_temperature to start or stop heating "
            "without changing the target temperature; use set_temperature instead of set_mode to change only "
            "the setpoint. Use set_boiler instead of set_mode for domestic hot water. Requires OLYMPIA_EMAIL "
            "and OLYMPIA_PASSWORD (never returned). The server does not check that the thermostat is online "
            "and does not require a particular current mode. Side effect: a real settings write that keeps "
            "the current setpoint and hot-water output; if that setpoint is unknown, nothing is written. "
            "Returns one object read back after the write, not an array: id, name, model, online, mode "
            "(heat or off), temperature, setpoint, burner_on, boiler_on, rssi, firmware."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "mode": {
                    "type": "string",
                    "enum": ["heat", "off"],
                    "description": (
                        "Space heating to store. \"heat\" turns it on, \"off\" turns it off. "
                        "Any other value is rejected and nothing is written."
                    ),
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
            "Turn the domestic hot-water output on or off. Use set_boiler instead of set_mode or "
            "set_temperature when the request is about hot water; use set_mode instead of set_boiler to "
            "start or stop space heating, and set_temperature instead of set_boiler to change the room "
            "target. Does not change heating mode or the setpoint. Requires OLYMPIA_EMAIL and "
            "OLYMPIA_PASSWORD (never returned). Heating need not already be on, and the server does not "
            "check that the thermostat is online. Side effect: a real settings write that keeps mode and "
            "setpoint; if the setpoint is unknown, nothing is written. Returns one object read back after "
            "the write, not an array: id, name, model, online, mode (heat or off), temperature, setpoint, "
            "burner_on, boiler_on, rssi, firmware."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "on": {
                    "type": "boolean",
                    "description": (
                        "true turns the domestic hot-water output on, false turns it off. Must be a boolean; "
                        "\"on\", \"yes\", or 1 is rejected and nothing is written."
                    ),
                },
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
