"""Loopback-only preview with simulated Home Assistant and dashboard data."""
import json
import os
import secrets
import sys
import tempfile
import threading
from pathlib import Path
from wsgiref.simple_server import make_server

sys.path.insert(0, str(Path(__file__).parent / "simple_ha_panel"))
from mock_ha import make_server as mock_server, TOKEN
from portable import Portable, write_private
from server import DemoServer
from wizard_app import WizardApp


class PreviewReader:
    def __init__(self, source):
        pass

    def read(self, path=None):
        if path is None:
            return [{"path": "lovelace", "title": "Overview"}]
        if path != "lovelace":
            raise ValueError("Unknown dashboard.")
        return [{"title": "Room", "cards": [{"type": "entities", "entities": [
            "light.fixture_desk", "switch.fixture_wall", "switch.fixture_middle",
            "media_player.fixture_tv", "binary_sensor.fixture_gaming_online"]}]}]

    def registry(self):
        return {}


def main():
    os.environ["PANEL_LOCAL_HTTP"] = "1"
    fixture, _ = mock_server()
    threading.Thread(target=fixture.serve_forever, daemon=True).start()
    with tempfile.TemporaryDirectory(prefix="simple-ha-panel-preview-") as data:
        write_private(Path(data) / "access.json", {"admin": secrets.token_urlsafe(32), "panel": secrets.token_urlsafe(32)})
        app = WizardApp(Portable(data), reader=PreviewReader)
        def local_admin(env, start):
            # This server binds only to 127.0.0.1. Ingress is simulated here only.
            env["REMOTE_ADDR"] = "172.30.32.2"
            env["HTTP_X_REMOTE_USER_ID"] = "local-preview"
            return app.handle(env, start, True)
        with make_server("127.0.0.1", 8765, local_admin, server_class=DemoServer) as server:
            print("Preview: http://127.0.0.1:8765/wizard/", flush=True)
            print("Simulated HA URL:", "http://127.0.0.1:" + str(fixture.server_port), flush=True)
            print("Simulated token:", TOKEN, flush=True)
            print("All actions use in-memory fixtures. Press Ctrl+C to stop.", flush=True)
            try:
                server.serve_forever()
            finally:
                fixture.shutdown()
                fixture.server_close()


if __name__ == "__main__":
    main()
