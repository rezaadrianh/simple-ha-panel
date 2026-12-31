import base64
import io
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from wsgiref.util import setup_testing_defaults

from ha_discovery import DashboardReader, DiscoveryError, tile_for, view_entities
from mock_ha import make_server, TOKEN
from portable import Portable
from wizard_app import PANEL_SESSION_AGE, PANEL_SESSION_RENEW_AFTER, WizardApp, password_matches


class FakeSocket:
    def __init__(self):
        self.sent = []
        self.replies = [
            {"type": "auth_required"}, {"type": "auth_ok"},
            {"id": 1, "success": True, "result": {
                "lovelace": {"component_name": "lovelace", "title": "Overview"},
                "hidden": {"component_name": "config"}}},
            {"id": 2, "success": True, "result": {"views": [
                {"title": "Room", "cards": [{"type": "entities", "entities": ["light.fixture_desk"]}]}]}}
        ]
        self.closed = False
    def recv(self):
        return json.dumps(self.replies.pop(0))
    def send(self, data):
        self.sent.append(json.loads(data))
    def close(self):
        self.closed = True


class DiscoveryTests(unittest.TestCase):
    def test_reader_only_uses_allowed_read_commands(self):
        socket = FakeSocket()
        source = type("Source", (), {"token": "test-token"})()
        views = DashboardReader(source, lambda _: socket).read("lovelace")
        self.assertEqual(view_entities(views[0]), ["light.fixture_desk"])
        self.assertEqual([m["type"] for m in socket.sent], ["auth", "get_panels", "lovelace/config"])
        self.assertTrue(socket.closed)
        socket = FakeSocket()
        with self.assertRaises(DiscoveryError):
            DashboardReader(source, lambda _: socket).read("hidden")
        self.assertEqual(len(socket.sent), 2)
        self.assertTrue(socket.closed)

    def test_only_known_containers_and_supported_capabilities(self):
        view = {"sections": [{"cards": [{"entity": "light.a"},
                    {"type": "custom:unsafe", "entity": "switch.secret"},
                    {"entities": ["light.a", {"entity": "switch.b"}]}]}]}
        self.assertEqual(view_entities(view), ["light.a", "switch.b"])
        light = {"entity_id": "light.a", "attributes": {"supported_color_modes": ["brightness"]}}
        self.assertEqual(tile_for(light, set())["kind"], "entity")
        tile = tile_for(light, {"light.turn_on", "light.turn_off"})
        self.assertTrue(tile["brightness"])
        self.assertEqual(tile_for({"entity_id": "camera.a"}, set())["kind"], "entity")
        button = tile_for({"entity_id": "button.a"}, {"button.press"})
        self.assertEqual(button["actions"]["run"]["service"], "button.press")

    def test_registry_returns_only_names_and_areas(self):
        socket = FakeSocket()
        socket.replies = [{"type": "auth_required"}, {"type": "auth_ok"},
            {"id": 1, "success": True, "result": [{"entity_id": "light.a", "device_id": "dev"}]},
            {"id": 2, "success": True, "result": [{"id": "dev", "name": "Lamp", "area_id": "room"}]},
            {"id": 3, "success": True, "result": [{"area_id": "room", "name": "Room"}]}]
        source = type("Source", (), {"token": "test-token"})()
        result = DashboardReader(source, lambda _: socket).registry()
        self.assertEqual(result, {"light.a": {"device": "Lamp", "area": "Room"}})
        self.assertEqual([m["type"] for m in socket.sent],
                         ["auth", "config/entity_registry/list", "config/device_registry/list", "config/area_registry/list"])


class WizardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)
        (self.path / "access.json").write_text(json.dumps({"admin": "a" * 32, "panel": "b" * 32}))
        self.server, self.fixture = make_server()
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.close)
        self.app = WizardApp(Portable(self.path), reader=lambda source: DashboardReader(source, lambda _: FakeSocket()))
        self.connection = {"url": "http://127.0.0.1:" + str(self.server.server_port), "token": TOKEN}

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def call(self, path, data=None, ingress=False, cookie="", extra=None):
        env = {}
        setup_testing_defaults(env)
        env.update(PATH_INFO=path, REMOTE_ADDR="172.30.32.2" if ingress else "127.0.0.1")
        if ingress:
            env["HTTP_X_REMOTE_USER_ID"] = "test-admin"
        if cookie:
            env["HTTP_COOKIE"] = cookie
        if data is not None:
            body = json.dumps(data).encode()
            env.update(REQUEST_METHOD="POST", CONTENT_TYPE="application/json", CONTENT_LENGTH=str(len(body)),
                       HTTP_X_PANEL_REQUEST="1", **{"wsgi.input": io.BytesIO(body)})
        if extra:
            env.update(extra)
        result = []
        body = b"".join(self.app.handle(env, lambda status, headers: result.extend([status, headers]), ingress))
        return int(result[0].split()[0]), dict(result[1]), body

    def test_ingress_pair_account_discovery_save_and_login(self):
        self.assertEqual(self.call("/wizard/")[0], 302)
        self.assertEqual(self.call("/wizard/api/status", {}, ingress=True,
                                   extra={"REMOTE_ADDR": "127.0.0.1"})[0], 403)
        self.assertEqual(self.call("/wizard/api/account", {"username": "owner", "password": "long-password-123"})[0], 403)
        status, _, body = self.call("/wizard/api/pair-code", {}, ingress=True)
        self.assertEqual(status, 200)
        code = json.loads(body)["code"]
        status, headers, _ = self.call("/auth/pair", {"code": code})
        self.assertEqual(status, 200)
        cookie = headers["Set-Cookie"].split(";")[0]
        self.assertIn("HttpOnly", headers["Set-Cookie"])
        self.assertIn("Secure", headers["Set-Cookie"])
        self.assertEqual(self.call("/auth/pair", {"code": code})[0], 401)
        self.assertEqual(self.call("/wizard/api/account", {"username": "owner", "password": "long-password-123"}, cookie=cookie)[0], 200)
        record = json.loads((self.path / "panel-user.json").read_text())
        self.assertTrue(password_matches("long-password-123", record["password"]))
        self.assertNotIn("long-password-123", (self.path / "panel-user.json").read_text())
        status, _, body = self.call("/wizard/api/catalog", self.connection, cookie=cookie)
        self.assertEqual(status, 200)
        catalog = json.loads(body)
        self.assertTrue(any(t["kind"] == "button" for t in catalog["tiles"]))
        status, _, body = self.call("/wizard/api/views", dict(self.connection, path="lovelace"), cookie=cookie)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["views"][0]["title"], "Room")
        tile = next(t for t in catalog["tiles"] if t["kind"] == "light" and t.get("brightness"))
        self.assertEqual(self.call("/wizard/api/save", dict(self.connection, tiles=[tile]), cookie=cookie)[0], 200)
        self.assertEqual(self.fixture.service_payloads, [])
        self.assertEqual(self.call("/wizard/api/finish", {}, cookie=cookie)[0], 200)
        self.assertEqual(self.call("/wizard/api/status", {}, cookie=cookie)[0], 403)
        status, headers, _ = self.call("/auth/login", {"username": "owner", "password": "long-password-123"})
        self.assertEqual(status, 200)
        panel_cookie = headers["Set-Cookie"].split(";")[0]
        self.assertEqual(self.call("/api/state", cookie=panel_cookie)[0], 200)
        self.assertEqual(self.call("/wizard/api/status", {}, cookie=panel_cookie)[0], 403)
        self.assertEqual(self.call("/auth/login", {"username": "owner", "password": "bad"})[0], 401)
        self.assertEqual(self.fixture.service_payloads, [])

    def test_lan_login_survives_restart_renews_and_can_be_revoked(self):
        now = int(time.time())
        account = {"username": "owner", "password": "long-password-123"}
        self.assertEqual(self.call("/wizard/api/account", account, ingress=True)[0], 200)
        tile = {"id": "outlet", "name": "Outlet", "group": "Room", "kind": "switch",
                "actions": {name: {"entity": "switch.fixture_outlet", "service": "switch.turn_" + name}
                            for name in ("on", "off")}}
        self.assertEqual(self.call("/wizard/api/save", dict(self.connection, tiles=[tile]), ingress=True)[0], 200)

        with patch("wizard_app.time.time", return_value=now):
            status, headers, _ = self.call("/auth/login", account)
            self.assertEqual(status, 200)
            cookie = headers["Set-Cookie"]
            self.assertIn("Max-Age=" + str(PANEL_SESSION_AGE), cookie)
            self.assertIn("Expires=", cookie)
            for flag in ("Secure", "HttpOnly", "SameSite=Strict"):
                self.assertIn(flag, cookie)
            device = cookie.split(";")[0]
            second = self.call("/auth/login", account)[1]["Set-Cookie"].split(";")[0]
            self.assertNotEqual(second, device)
            self.assertNotIn(device.split("=", 1)[1], self.app.account.read_text())

        self.app = WizardApp(Portable(self.path))
        with patch("wizard_app.time.time", return_value=now + 43200 + 1):
            self.assertEqual(self.call("/", cookie=device)[0], 200)
            self.assertEqual(self.call("/login", cookie=device)[1]["Location"], "./")
            status, headers, _ = self.call("/api/state", cookie=device)
            self.assertEqual(status, 200)
            self.assertEqual(headers["X-Panel-Session"], "lan")
            self.assertNotIn("Set-Cookie", headers)
            self.assertEqual(self.call("/wizard/api/status", {}, cookie=device)[0], 403)

        with patch("wizard_app.time.time", return_value=now + PANEL_SESSION_RENEW_AFTER):
            status, headers, _ = self.call("/api/state", cookie=device)
            self.assertEqual(status, 200)
            self.assertIn("Max-Age=" + str(PANEL_SESSION_AGE), headers["Set-Cookie"])
        self.app = WizardApp(Portable(self.path))
        with patch("wizard_app.time.time", return_value=now + PANEL_SESSION_AGE + 1):
            self.assertEqual(self.call("/api/state", cookie=device)[0], 200)
            expired, _, raw = self.call("/api/state", cookie=second)
            self.assertEqual(expired, 401)
            self.assertEqual(json.loads(raw)["code"], "panel_sign_in_required")
            headers = self.call("/auth/logout", {}, cookie=device)[1]
            self.assertIn("Max-Age=0", headers["Set-Cookie"])
            self.assertEqual(self.call("/api/state", cookie=device)[0], 401)
            fresh = self.call("/auth/login", account)[1]["Set-Cookie"].split(";")[0]
            self.assertEqual(self.call("/wizard/api/account", dict(account, password="new-password-123"), ingress=True)[0], 200)
            self.assertEqual(self.call("/api/state", cookie=fresh)[0], 401)
        self.assertEqual(self.fixture.service_payloads, [])

    @patch.dict(os.environ, {"SUPERVISOR_TOKEN": "fixture-only"})
    def test_lan_pairing_requires_applied_listener_and_reports_active_port(self):
        info = {"options":{"lan_https":True}, "network":{"18443/tcp":24443}}
        with patch.object(self.app.supervisor, "request", return_value=info):
            self.assertEqual(self.call("/pair")[0], 200)
            self.assertEqual(self.call("/wizard/api/pair-code", {}, ingress=True)[0], 409)
            self.app.lan_listener_ready = True
            status, _, body = self.call("/wizard/api/pair-code", {}, ingress=True)
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body)["lan_port"], 24443)
            self.app.lan_restart_required = True
            self.assertEqual(self.call("/wizard/api/pair-code", {}, ingress=True)[0], 409)
            self.assertFalse(json.loads(self.call("/wizard/api/status", {}, ingress=True)[2])["lan_ready"])

    def test_csrf_rate_limit_and_legacy_install(self):
        self.assertEqual(self.call("/wizard/api/status", {}, ingress=True,
                                   extra={"HTTP_X_PANEL_REQUEST": ""})[0], 403)
        for _ in range(5):
            self.assertEqual(self.call("/auth/login", {"username": "n", "password": "bad"})[0], 401)
        self.assertEqual(self.call("/auth/login", {"username": "n", "password": "bad"})[0], 429)
        auth = base64.b64encode(("admin:" + "a" * 32).encode()).decode()
        self.assertEqual(self.call("/setup/config", extra={"HTTP_AUTHORIZATION": "Basic " + auth})[0], 200)

    def test_outlet_class_can_be_saved_as_an_ordinary_switch(self):
        self.fixture.entities["switch.fixture_outlet"]["attributes"]["device_class"] = "outlet"
        self.call("/wizard/api/account", {"username": "owner", "password": "long-password-123"}, ingress=True)
        tile = {"id": "outlet", "name": "Outlet", "group": "Room", "kind": "switch",
                "actions": {name: {"entity": "switch.fixture_outlet", "service": "switch.turn_" + name}
                            for name in ("on", "off")}}
        self.assertEqual(self.call("/wizard/api/save", dict(self.connection, tiles=[tile]), ingress=True)[0], 200)
        self.assertEqual(self.app.panel.panel.tiles[0]["kind"], "switch")
        self.assertEqual(self.fixture.service_payloads, [])

    def test_button_requires_one_use_confirmation_and_readonly_blocks(self):
        self.call("/wizard/api/account", {"username": "owner", "password": "long-password-123"}, ingress=True)
        tile = {"id": "button", "name": "Button", "group": "Room", "kind": "button",
                "actions": {"run": {"entity": "button.fixture_wake_homelab", "service": "button.press"}}}
        self.assertEqual(self.call("/wizard/api/save", dict(self.connection, tiles=[tile]), ingress=True)[0], 200)
        revision = self.app.panel.panel.revision
        payload = {"id": "button", "action": "run", "revision": revision, "request_id": "a" * 32}
        self.assertEqual(self.call("/api/action", payload, ingress=True)[0], 409)
        status, _, body = self.call("/api/confirm", payload, ingress=True)
        self.assertEqual(status, 200)
        payload["confirmation"] = json.loads(body)["confirmation"]
        with patch.dict(os.environ, {"PANEL_CONTROL_READ_ONLY": "1"}):
            self.assertEqual(self.call("/api/action", payload, ingress=True)[0], 403)
        self.assertEqual(self.fixture.service_payloads, [])
        self.assertEqual(self.call("/api/action", payload, ingress=True)[0], 200)
        self.assertEqual(self.call("/api/action", payload, ingress=True)[0], 409)
        self.assertEqual(len(self.fixture.service_payloads), 1)

    def test_standalone_bootstrap_uses_legacy_admin_only(self):
        self.app = WizardApp(Portable(self.path), standalone=True)
        self.assertEqual(self.call("/wizard/")[0], 401)
        auth = base64.b64encode(("admin:" + "a" * 32).encode()).decode()
        headers = {"HTTP_AUTHORIZATION": "Basic " + auth}
        self.assertEqual(self.call("/wizard/", extra=headers)[0], 200)
        self.assertEqual(self.call("/wizard/api/status", {}, extra=headers)[0], 200)


if __name__ == "__main__":
    unittest.main()
