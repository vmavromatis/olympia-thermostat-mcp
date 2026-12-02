"""Runs the MCP server as a real stdio subprocess against the local fake API."""
import json, os, subprocess, sys, threading, unittest
from http.server import HTTPServer

from test_olympia import STATE, Fake

HERE = os.path.dirname(os.path.abspath(__file__))


class McpTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = HTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown(); cls.srv.server_close()

    def setUp(self):
        STATE.update(puts=[], dev={"id": 7, "name": "Home", "type_name": "BS-851",
            "status": {"is_on": True, "boiler_on": False, "burner_on": True, "temperature": 19.4, "is_online": True},
            "setting": {"setpoint": 21.0}})
        self.env = dict(os.environ, OLYMPIA_API_URL=f"http://127.0.0.1:{self.srv.server_port}",
                        OLYMPIA_EMAIL="a@b.c", OLYMPIA_PASSWORD="pw")

    def session(self, *calls, env=None):
        msgs = [{"jsonrpc": "2.0", "id": 0, "method": "initialize",
                 "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"}]
        msgs += [{"jsonrpc": "2.0", "id": i + 1, "method": m, "params": p} for i, (m, p) in enumerate(calls)]
        proc = subprocess.run([sys.executable, os.path.join(HERE, "olympia_mcp.py")],
                              input="\n".join(json.dumps(m) for m in msgs) + "\n",
                              capture_output=True, text=True, env=env or self.env, timeout=30)
        out = [json.loads(l) for l in proc.stdout.splitlines()]
        self.assertEqual(out[0]["result"]["serverInfo"]["name"], "olympia-thermostat")
        return out[1:], proc.stdout + proc.stderr

    def tool(self, name, **args):
        return ("tools/call", {"name": name, "arguments": args})

    def test_lists_four_tools(self):
        (r,), _ = self.session(("tools/list", {}))
        self.assertEqual([t["name"] for t in r["result"]["tools"]], ["status", "set_temperature", "set_mode", "set_boiler"])

    def test_status(self):
        (r,), _ = self.session(self.tool("status"))
        s = json.loads(r["result"]["content"][0]["text"])[0]
        self.assertFalse(r["result"]["isError"])
        self.assertEqual((s["mode"], s["setpoint"], s["temperature"]), ("heat", 21.0, 19.4))

    def test_writes_keep_other_fields(self):
        self.session(self.tool("set_temperature", celsius=22.5), self.tool("set_mode", mode="off"), self.tool("set_boiler", on=True))
        self.assertEqual(STATE["puts"], [
            {"turn_on": "true", "boiler_on": "false", "setpoint": "22.5"},
            {"turn_on": "false", "boiler_on": "false", "setpoint": "22.5"},
            {"turn_on": "false", "boiler_on": "true", "setpoint": "22.5"},
        ])

    def test_bad_input_is_tool_error_and_sends_nothing(self):
        out, _ = self.session(self.tool("set_temperature", celsius=40), self.tool("set_mode", mode="cool"),
                              self.tool("set_boiler", on="yes"))
        self.assertTrue(all(r["result"]["isError"] for r in out))
        self.assertEqual(STATE["puts"], [])

    def test_bad_login_does_not_leak_password(self):
        env = dict(self.env, OLYMPIA_PASSWORD="s3cret-value")
        (r,), raw = self.session(self.tool("status"), env=env)
        self.assertTrue(r["result"]["isError"])
        self.assertNotIn("s3cret-value", raw)
        self.assertNotIn("a@b.c", raw)

    def test_missing_creds(self):
        env = {k: v for k, v in self.env.items() if k != "OLYMPIA_PASSWORD"}
        (r,), _ = self.session(self.tool("status"), env=env)
        self.assertIn("OLYMPIA_PASSWORD", r["result"]["content"][0]["text"])

    def test_unknown_method(self):
        (r,), _ = self.session(("nope", {}))
        self.assertEqual(r["error"]["code"], -32601)

    def test_descriptions_separate_the_four_tools(self):
        import olympia_mcp
        tools = {t["name"]: t for t in olympia_mcp.TOOLS}
        status, temp = tools["status"]["description"], tools["set_temperature"]["description"]
        mode, boiler = tools["set_mode"]["description"], tools["set_boiler"]["description"]
        self.assertIn("instead of set_temperature", status)
        self.assertIn("write nothing", status)
        self.assertIn("instead of set_mode", temp)
        self.assertIn("instead of set_temperature", temp)
        self.assertIn("does not turn heating on", temp)
        self.assertIn("instead of set_temperature", mode)
        self.assertIn("Use set_boiler instead of set_mode", mode)
        self.assertIn("instead of set_mode", boiler)
        self.assertIn("instead of set_boiler", boiler)
        for text in (status, temp, mode, boiler):
            self.assertIn("OLYMPIA_EMAIL", text)
            self.assertIn("online", text)
        self.assertIn("0.1", tools["set_temperature"]["inputSchema"]["properties"]["celsius"]["description"])
        self.assertIn("OLYMPIA_DEVICE", tools["status"]["inputSchema"]["properties"]["device"]["description"])
        self.assertEqual(tools["status"]["annotations"],
                         {"title": "Thermostat status", "readOnlyHint": True, "openWorldHint": True})
        for name in ("set_temperature", "set_mode", "set_boiler"):
            self.assertFalse(tools[name]["annotations"]["readOnlyHint"])
            self.assertFalse(tools[name]["annotations"]["destructiveHint"])
            self.assertTrue(tools[name]["annotations"]["idempotentHint"])
            self.assertTrue(tools[name]["annotations"]["openWorldHint"])


if __name__ == "__main__":
    unittest.main()
