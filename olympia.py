#!/usr/bin/env python3
"""Small CLI for Olympia Electronics Wi-Fi thermostats (BS-850 / BS-851).

Talks to the unofficial cloud API the Olympia mobile app uses. Credentials come
from OLYMPIA_EMAIL and OLYMPIA_PASSWORD and are never printed or logged.
Standard library only.
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

API = os.environ.get("OLYMPIA_API_URL", "https://iot-api.olympia-electronics.gr/v1")
TIMEOUT = 20


class ApiError(Exception):
    pass


def _request(method, path, token=None, json_body=None, form=None):
    headers = {"Accept": "application/json"}
    data = None
    if json_body is not None:
        data = json.dumps(json_body).encode()
        headers["Content-Type"] = "application/json"
    elif form is not None:
        data = urllib.parse.urlencode(form).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    if token:
        headers["Authorization"] = f"JWT {token}"
    req = urllib.request.Request(API + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as res:
            body = res.read().decode() or "{}"
            return json.loads(body)
    except urllib.error.HTTPError as err:
        # Never echo request data: it may hold credentials.
        raise ApiError(f"{method} {path} failed: HTTP {err.code}") from None
    except urllib.error.URLError as err:
        raise ApiError(f"{method} {path} failed: {err.reason}") from None


def login():
    email, password = os.environ.get("OLYMPIA_EMAIL"), os.environ.get("OLYMPIA_PASSWORD")
    if not email or not password:
        raise ApiError("set OLYMPIA_EMAIL and OLYMPIA_PASSWORD")
    token = _request("POST", "/users/login/", json_body={"email": email, "password": password}).get("token")
    if not token:
        raise ApiError("login response had no token")
    return token


def thermostats(token):
    return _request("GET", "/thermostats/", token=token).get("results", [])


def pick(devices, wanted):
    if not devices:
        raise ApiError("no thermostats on this account")
    if wanted is None:
        if len(devices) > 1:
            raise ApiError("several thermostats; pass --device <id>: " + ", ".join(str(d.get("id")) for d in devices))
        return devices[0]
    for d in devices:
        if str(d.get("id")) == str(wanted) or d.get("name") == wanted:
            return d
    raise ApiError(f"no thermostat {wanted!r}")


def summary(d):
    st, se = d.get("status") or {}, d.get("setting") or {}
    return {
        "id": d.get("id"),
        "name": d.get("name"),
        "model": d.get("type_name"),
        "online": st.get("is_online"),
        "mode": "heat" if st.get("is_on") else "off",
        "temperature": st.get("temperature"),
        "setpoint": se.get("setpoint", st.get("setpoint")),
        "burner_on": st.get("burner_on"),
        "boiler_on": st.get("boiler_on"),
        "rssi": st.get("rssi"),
        "firmware": d.get("firmware_version"),
    }


def build_settings(device, *, turn_on=None, boiler_on=None, setpoint=None):
    """Full settings payload; unspecified fields keep the device's current value."""
    st, se = device.get("status") or {}, device.get("setting") or {}
    if turn_on is None:
        turn_on = bool(st.get("is_on", False))
    if boiler_on is None:
        boiler_on = bool(st.get("boiler_on", False))
    if setpoint is None:
        setpoint = se.get("setpoint", st.get("setpoint"))
        if setpoint is None:
            raise ApiError("current setpoint unknown; pass a temperature explicitly")
    return {
        "turn_on": "true" if turn_on else "false",
        "boiler_on": "true" if boiler_on else "false",
        "setpoint": str(round(float(setpoint), 1)),
    }


def main(argv=None):
    p = argparse.ArgumentParser(prog="olympia", description=__doc__.splitlines()[0])
    p.add_argument("--device", help="thermostat id or name (needed only with several)")
    p.add_argument("--dry-run", action="store_true", help="print the write payload, send nothing")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status", help="show thermostat state (read-only)")
    t = sub.add_parser("temp", help="set target temperature in C")
    t.add_argument("celsius", type=float)
    m = sub.add_parser("mode", help="heating on or off")
    m.add_argument("mode", choices=["heat", "off"])
    b = sub.add_parser("boiler", help="hot-water boiler output on or off")
    b.add_argument("state", choices=["on", "off"])
    a = p.parse_args(argv)

    if a.cmd == "temp" and not 5.0 <= a.celsius <= 30.0:
        p.error("temperature must be between 5 and 30 C")

    try:
        token = login()
        devices = thermostats(token)
        if a.cmd == "status":
            chosen = [pick(devices, a.device)] if a.device else devices
            print(json.dumps([summary(d) for d in chosen], indent=2, ensure_ascii=False))
            return 0
        dev = pick(devices, a.device)
        if a.cmd == "temp":
            change = {"setpoint": a.celsius}
        elif a.cmd == "mode":
            change = {"turn_on": a.mode == "heat"}
        else:
            change = {"boiler_on": a.state == "on"}
        payload = build_settings(dev, **change)
        if a.dry_run:
            print(json.dumps({"device": dev.get("id"), "would_send": payload}, indent=2))
            return 0
        _request("PUT", f"/thermostats/{dev.get('id')}/settings/", token=token, form=payload)
        fresh = pick(thermostats(token), dev.get("id"))
        print(json.dumps(summary(fresh), indent=2, ensure_ascii=False))
        return 0
    except ApiError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
