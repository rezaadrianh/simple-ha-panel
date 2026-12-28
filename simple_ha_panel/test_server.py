import base64
import io
import json
import socket
import sys
import threading
import unittest
import urllib.request
from pathlib import Path
from wsgiref.simple_server import make_server as make_panel_server
from wsgiref.util import setup_testing_defaults

from server import DEMO_TILES, Demo, DemoServer, HomeAssistant, Panel

from mock_ha import TOKEN, make_server


def call(app, path, payload=None, key=None, action_header=True):
    env = {}
    setup_testing_defaults(env)
    env["PATH_INFO"] = path
    if key:
        env["HTTP_AUTHORIZATION"] = "Basic " + base64.b64encode(("panel:" + key).encode()).decode()
    if payload is not None:
        data = json.dumps(payload).encode()
        env.update(REQUEST_METHOD="POST", CONTENT_TYPE="application/json",
                   CONTENT_LENGTH=str(len(data)), **{"wsgi.input": io.BytesIO(data)})
        if action_header:
            env["HTTP_X_PANEL_REQUEST"] = "1"
    result = []
    raw = b"".join(app(env, lambda status, headers: result.append(status)))
    return int(result[0].split()[0]), raw


class PanelTests(unittest.TestCase):
    def test_idle_browser_socket_does_not_block_the_panel(self):
        panel = Panel(Demo(), DEMO_TILES)
        with make_panel_server("127.0.0.1", 0, panel, server_class=DemoServer) as server:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                with socket.create_connection(("127.0.0.1", server.server_port), timeout=2):
                    client = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                    url = f"http://127.0.0.1:{server.server_port}/api/state"
                    with client.open(url, timeout=2) as response:
                        self.assertTrue(json.load(response)["demo"])
            finally:
                server.shutdown()
                worker.join()

    def test_demo(self):
        panel = Panel(Demo(), DEMO_TILES)
        self.assertEqual(call(panel, "/", None)[0], 200)
        self.assertEqual(call(panel, "/api/action", {"id": 0, "state": "off"})[0], 200)
        self.assertEqual(json.loads(call(panel, "/api/state")[1])["tiles"][0]["state"], "on")
        self.assertEqual(call(panel, "/api/action", {"id": 0, "state": "off"})[0], 409)

    def test_real_transport_uses_fixture_and_keeps_token_server_side(self):
        server, fixture = make_server()
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            key = "fixture-password-123"
            panel = Panel(HomeAssistant(f"http://127.0.0.1:{server.server_port}", TOKEN),
                          [{"name": "Desk", "entity": "light.fixture_desk"}], key)
            body = {"id": 0, "state": "on"}
            self.assertEqual(call(panel, "/api/action", body)[0], 401)
            self.assertEqual(call(panel, "/api/action", body, key, action_header=False)[0], 403)
            self.assertEqual(call(panel, "/api/action", {"id": 1}, key)[0], 404)
            self.assertEqual(call(panel, "/api/action", {"id": 0, "state": "off"}, key)[0], 409)
            self.assertEqual(fixture.service_payloads, [])
            self.assertEqual(call(panel, "/api/action", body, key)[0], 200)
            self.assertEqual(fixture.service_payloads,
                             [("/api/services/light/turn_off", {"entity_id": "light.fixture_desk"})])
            status, raw = call(panel, "/api/state", key=key)
            self.assertEqual(status, 200)
            self.assertNotIn(TOKEN.encode(), raw)
            self.assertEqual(json.loads(raw)["tiles"][0]["state"], "off")
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


if __name__ == "__main__":
    unittest.main()
