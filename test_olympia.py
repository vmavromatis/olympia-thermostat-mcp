"""Runs the CLI against a local fake API to check login, reads and writes."""
import io, json, os, threading, unittest, urllib.parse
from contextlib import redirect_stdout, redirect_stderr
from http.server import BaseHTTPRequestHandler, HTTPServer

STATE = {}

class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def _send(self, code, body):
        self.send_response(code); self.send_header("Content-Type", "application/json"); self.end_headers()
        self.wfile.write(json.dumps(body).encode())
    def _body(self):
        return self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()
    def do_POST(self):
        creds = json.loads(self._body())
        if creds == {"email": "a@b.c", "password": "pw"}: self._send(200, {"token": "tok"})
        else: self._send(401, {})
    def do_GET(self):
        if self.headers.get("Authorization") != "JWT tok": return self._send(401, {})
        self._send(200, {"results": [STATE["dev"]]})
    def do_PUT(self):
        if self.headers.get("Authorization") != "JWT tok": return self._send(401, {})
        f = dict(urllib.parse.parse_qsl(self._body()))
        STATE["puts"].append(f)
        st = STATE["dev"]["status"]
        st["is_on"], st["boiler_on"] = f["turn_on"] == "true", f["boiler_on"] == "true"
        STATE["dev"]["setting"]["setpoint"] = float(f["setpoint"])
        self._send(200, {})

class CliTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = HTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        os.environ["OLYMPIA_API_URL"] = f"http://127.0.0.1:{cls.srv.server_port}"
        global olympia
        import olympia
        olympia.API = os.environ["OLYMPIA_API_URL"]

    def setUp(self):
        os.environ.update(OLYMPIA_EMAIL="a@b.c", OLYMPIA_PASSWORD="pw")
        STATE.update(puts=[], dev={"id": 7, "name": "Home", "type_name": "BS-851",
            "status": {"is_on": True, "boiler_on": False, "burner_on": True, "temperature": 19.4, "is_online": True},
            "setting": {"setpoint": 21.0}})

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = olympia.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_status(self):
        code, out, _ = self.run_cli("status")
        s = json.loads(out)[0]
        self.assertEqual((code, s["mode"], s["setpoint"], s["temperature"]), (0, "heat", 21.0, 19.4))

    def test_temp_keeps_other_fields(self):
        self.run_cli("temp", "22.5")
        self.assertEqual(STATE["puts"], [{"turn_on": "true", "boiler_on": "false", "setpoint": "22.5"}])

    def test_mode_and_boiler(self):
        self.run_cli("mode", "off"); self.run_cli("boiler", "on")
        self.assertEqual(STATE["puts"][-1], {"turn_on": "false", "boiler_on": "true", "setpoint": "21.0"})

    def test_dry_run_sends_nothing(self):
        code, out, _ = self.run_cli("--dry-run", "temp", "18")
        self.assertEqual((code, STATE["puts"]), (0, []))
        self.assertEqual(json.loads(out)["would_send"]["setpoint"], "18.0")

    def test_bad_login_does_not_leak_password(self):
        os.environ["OLYMPIA_PASSWORD"] = "s3cret-value"
        code, out, err = self.run_cli("status")
        self.assertEqual(code, 1)
        self.assertNotIn("s3cret-value", out + err)

    def test_missing_creds(self):
        del os.environ["OLYMPIA_PASSWORD"]
        code, _, err = self.run_cli("status")
        self.assertEqual(code, 1); self.assertIn("OLYMPIA_PASSWORD", err)

if __name__ == "__main__":
    unittest.main()
