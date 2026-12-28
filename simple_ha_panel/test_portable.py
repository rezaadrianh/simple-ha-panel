import base64
import io
import json
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from unittest.mock import patch
from pathlib import Path
from wsgiref.util import setup_testing_defaults

from bootstrap import main as bootstrap
from mock_ha import make_server, TOKEN
from portable import Portable


class PortableTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.keys = {"admin": "admin-password-123456", "panel": "panel-password-123456"}
        (self.directory / "access.json").write_text(json.dumps(self.keys), encoding="utf-8")
        self.app = Portable(self.directory)
        self.server, self.fixture = make_server()
        self.worker = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.worker.start()
        self.addCleanup(self.close_server)
        self.url = "http://127.0.0.1:" + str(self.server.server_port)

    def close_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.worker.join()

    def call(self, path, user=None, payload=None, extra=None):
        env = {}
        setup_testing_defaults(env)
        env["PATH_INFO"] = path
        if user:
            credentials = (user + ":" + self.keys[user]).encode()
            env["HTTP_AUTHORIZATION"] = "Basic " + base64.b64encode(credentials).decode()
        if payload is not None:
            body = json.dumps(payload).encode()
            env.update(REQUEST_METHOD="POST", CONTENT_TYPE="application/json",
                       CONTENT_LENGTH=str(len(body)), HTTP_X_PANEL_REQUEST="1")
            env["wsgi.input"] = io.BytesIO(body)
        if extra:
            env.update(extra)
        result = []
        body = b"".join(self.app(env, lambda status, headers: result.append(status)))
        return int(result[0].split()[0]), body

    def test_setup_requires_admin_and_persists_without_device_commands(self):
        self.assertEqual(self.call("/setup/")[0], 401)
        self.assertEqual(self.call("/setup/", "panel")[0], 401)
        connection = {"url": self.url, "token": TOKEN}
        self.assertEqual(self.call("/setup/discover", "admin", connection)[0], 200)
        tile = {"id": "lamp", "name": "Lamp", "group": "Room", "kind": "light",
                "actions": {name: {"entity": "light.fixture_desk", "service": "light.turn_" + name}
                            for name in ("on", "off")}}
        self.assertEqual(self.call("/setup/save", "admin", {**connection, "tiles": [tile]})[0], 200)
        self.assertEqual(self.fixture.service_payloads, [])
        self.app = Portable(self.directory)
        self.assertEqual(self.call("/api/state", "panel")[0], 200)
        self.assertNotIn(TOKEN.encode(), self.call("/setup/config", "admin")[1])
        self.assertEqual(self.fixture.service_payloads, [])

    def test_invalid_mapping_preserves_configuration(self):
        bad = {"url": self.url, "token": TOKEN, "tiles": [{"id": "bad", "kind": "light",
               "name": "Bad", "group": "Room", "actions": {
                   "on": {"entity": "light.missing", "service": "light.turn_on"}}}]}
        self.assertEqual(self.call("/setup/save", "admin", bad)[0], 400)
        self.assertFalse((self.directory / "config.json").exists())
        self.assertEqual(self.fixture.service_payloads, [])

    def configure(self):
        tile = {"id": "lamp", "name": "Lamp", "group": "Room", "kind": "light",
                "actions": {name: {"entity": "light.fixture_desk", "service": "light.turn_" + name}
                            for name in ("on", "off")}}
        config = {"url": self.url, "token": TOKEN, "tiles": [tile]}
        self.assertEqual(self.call("/setup/save", "admin", config)[0], 200)
        return config

    def test_saved_token_never_sent_to_a_different_origin(self):
        self.configure()
        other = self.url.replace("127.0.0.1", "localhost")
        count = len(self.fixture.requests)
        for endpoint in ("/setup/discover", "/setup/save"):
            status, body = self.call(endpoint, "admin", {"url": other, "tiles": []})
            self.assertEqual(status, 400)
            self.assertIn(b"token", body)
        self.assertEqual(len(self.fixture.requests), count)
        self.assertEqual(self.call("/setup/discover", "admin", {"url": self.url + "/"})[0], 200)
        self.assertEqual(self.call("/setup/discover", "admin", {"url": other, "token": TOKEN})[0], 200)
        self.assertEqual(self.fixture.service_payloads, [])

    def test_discovery_capabilities_and_safe_demo(self):
        status, body = self.call("/setup/discover", "admin", {"url": self.url, "token": TOKEN})
        self.assertEqual(status, 200)
        data = json.loads(body)
        lamp = next(x for x in data["states"] if x["entity"] == "light.fixture_desk")
        self.assertTrue(lamp["brightness"])
        self.assertIn("media_actions", data)
        self.assertEqual(self.call("/demo/")[0], 401)
        self.assertEqual(self.call("/demo/", "panel")[0], 401)
        self.assertEqual(self.call("/demo/", "admin")[0], 200)
        self.assertTrue(json.loads(self.call("/demo/api/state", "admin")[1])["demo"])
        self.assertEqual(self.fixture.service_payloads, [])

    def test_invalid_inputs_and_auth_errors_are_actionable(self):
        self.configure()
        before = (self.directory / "config.json").read_bytes()
        for tiles in (None, {}, [None], ["invalid"]):
            self.assertEqual(self.call("/setup/save", "admin", {"url": self.url, "tiles": tiles})[0], 400)
        status, body = self.call("/setup/discover", "admin", {"url": self.url, "token": "wrong"})
        self.assertEqual(status, 502)
        self.assertIn(b"token", body)
        self.assertEqual((self.directory / "config.json").read_bytes(), before)
        self.assertEqual(self.fixture.service_payloads, [])

    def test_ingress_requires_supervisor_and_protects_setup(self):
        self.configure()
        supervisor = {"REMOTE_ADDR": "172.30.32.2", "HTTP_X_REMOTE_USER_ID": "fixture-user"}
        with patch.dict("os.environ", {"PANEL_INGRESS": "1"}):
            self.assertEqual(self.call("/api/state", "panel")[0], 403)
            self.assertEqual(self.call("/api/state", extra={"REMOTE_ADDR": "172.30.32.2"})[0], 403)
            self.assertEqual(self.call("/api/state", extra=supervisor)[0], 200)
            status, page = self.call("/setup/", extra=supervisor)
            self.assertEqual(status, 200)
            self.assertIn(b'data-ingress="1"', page)
            self.assertEqual(self.call("/setup/config", extra=supervisor)[0], 403)
            admin = dict(supervisor, HTTP_X_PANEL_ADMIN=self.keys["admin"])
            self.assertEqual(self.call("/setup/config", extra=admin)[0], 200)
            self.assertEqual(self.call("/setup/config", extra=dict(supervisor, HTTP_X_PANEL_ADMIN="wrong"))[0], 403)
            self.assertEqual(self.call("/demo/", extra=supervisor)[0], 200)
        self.assertEqual(self.fixture.service_payloads, [])

    def test_incomplete_power_tile_is_rejected_and_legacy_config_still_loads(self):
        tile = {"id": "pc", "name": "Computer", "group": "Room", "kind": "pc", "actions": {}}
        config = {"url": self.url, "token": TOKEN, "tiles": [tile]}
        status, response = self.call("/setup/save", "admin", config)
        self.assertEqual(status, 400)
        self.assertIn(b"required action", response)
        self.assertFalse((self.directory / "config.json").exists())
        (self.directory / "config.json").write_text(json.dumps(config), encoding="utf-8")
        self.app = Portable(self.directory)
        self.assertEqual(self.call("/api/state", "panel")[0], 200)
        self.assertEqual(self.fixture.service_payloads, [])

    def test_reused_tile_id_rejects_old_tab_and_accepts_current_tab_once(self):
        config = self.configure()
        old = json.loads(self.call("/api/state", "panel")[1])["tiles"][0]
        for binding in config["tiles"][0]["actions"].values():
            binding["entity"] = "light.fixture_right"
        self.assertEqual(self.call("/setup/save", "admin", config)[0], 200)
        current = json.loads(self.call("/api/state", "panel")[1])["tiles"][0]
        self.assertNotEqual(old["revision"], current["revision"])
        payload = {"id": "lamp", "action": "off", "state": "on",
                   "request_id": "test-request-stale-tab", "revision": old["revision"]}
        self.assertEqual(self.call("/api/action", "panel", payload)[0], 409)
        self.assertEqual(self.fixture.service_payloads, [])
        payload["revision"] = current["revision"]
        self.assertEqual(self.call("/api/action", "panel", payload)[0], 200)
        self.assertEqual(self.call("/api/action", "panel", payload)[0], 409)
        self.assertEqual(len(self.fixture.service_payloads), 1)
        self.assertEqual(self.fixture.entities["light.fixture_desk"]["state"], "on")
        self.assertEqual(self.fixture.entities["light.fixture_right"]["state"], "off")

    def test_power_confirmation_is_bound_to_configuration(self):
        tile = {"id": "outlet", "name": "Outlet", "group": "Room", "kind": "outlet",
                "feedback": "binary_sensor.fixture_gaming_online",
                "actions": {name: {"entity": "switch.fixture_outlet", "service": "switch.turn_" + name}
                            for name in ("on", "off")}}
        config = {"url": self.url, "token": TOKEN, "tiles": [tile]}
        self.assertEqual(self.call("/setup/save", "admin", config)[0], 200)
        def revision():
            return json.loads(self.call("/api/state", "panel")[1])["tiles"][0]["revision"]
        payload = {"id": "outlet", "action": "off", "revision": revision(),
                   "request_id": "test-request-outlet-revision"}
        status, body = self.call("/api/confirm", "panel", payload)
        self.assertEqual(status, 200)
        payload["confirmation"] = json.loads(body)["confirmation"]
        self.assertEqual(self.call("/setup/save", "admin", config)[0], 200)
        self.assertEqual(self.call("/api/confirm", "panel", payload)[0], 409)
        self.assertEqual(self.call("/api/action", "panel", payload)[0], 409)
        payload["revision"] = revision()
        self.assertEqual(self.call("/api/action", "panel", payload)[0], 409)
        self.assertEqual(self.fixture.service_payloads, [])
        self.fixture.entities["binary_sensor.fixture_gaming_online"]["state"] = "off"
        status, body = self.call("/api/confirm", "panel", payload)
        self.assertEqual(status, 200)
        payload["confirmation"] = json.loads(body)["confirmation"]
        feedback = {"state": "off", "last_reported": datetime.now(timezone.utc).isoformat()}
        with patch.object(self.app.panel.source, "reported_state", return_value=feedback):
            with patch("live_panel.time.sleep"):
                self.assertEqual(self.call("/api/action", "panel", payload)[0], 200)
        self.assertEqual(self.call("/api/action", "panel", payload)[0], 409)
        self.assertEqual(len(self.fixture.service_payloads), 1)

    def test_save_waits_for_existing_request(self):
        config = self.configure()
        entered, release, saved = threading.Event(), threading.Event(), threading.Event()
        results = []
        def slow_call(panel, environ, start):
            entered.set()
            if not release.wait(5):
                raise RuntimeError("test timed out")
            return panel.reply(start, "200 OK", {})
        def save():
            results.append(self.call("/setup/save", "admin", config)[0])
            saved.set()
        with patch("live_panel.LivePanel.__call__", slow_call):
            reader = threading.Thread(target=lambda: self.call("/api/state", "panel"))
            writer = threading.Thread(target=save)
            reader.start()
            self.assertTrue(entered.wait(3))
            writer.start()
            try:
                self.assertFalse(saved.wait(.15))
            finally:
                release.set()
                reader.join(5)
                writer.join(5)
        self.assertEqual(results, [200])
        self.assertFalse(reader.is_alive() or writer.is_alive())
        self.assertEqual(self.fixture.service_payloads, [])


if __name__ == "__main__":
    unittest.main()
