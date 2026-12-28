"""Local Home Assistant fixture. All actions affect in-memory test data only."""
import argparse
import json
import socket
import struct
import threading
import time
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

TOKEN = "fixture-access"
REFRESH = "fixture-refresh"


def entity(identifier, state, **attributes):
    return {"entity_id": identifier, "state": state,
            "attributes": {"friendly_name": identifier.split(".")[1].replace("_", " ").title(), **attributes}}


def png():
    def chunk(kind, payload):
        return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\x00\xff\x8a\x24")) + chunk(b"IEND", b""))


class Fixture:
    def __init__(self):
        devices = [
            entity("binary_sensor.fixture_gaming_online", "on"),
            entity("binary_sensor.fixture_homelab_online", "on"),
            entity("switch.fixture_gaming", "on"),
            entity("switch.fixture_outlet", "on"),
            entity("button.fixture_wake_homelab", "unknown"),
            entity("light.fixture_desk", "on", brightness=128, supported_color_modes=["rgb", "color_temp"],
                   min_color_temp_kelvin=2700, max_color_temp_kelvin=6500, color_temp_kelvin=4000),
            entity("switch.fixture_wall", "off"),
            entity("light.fixture_right", "on", supported_color_modes=["onoff"]),
            entity("switch.fixture_middle", "on"),
            entity("switch.fixture_left", "on"),
            entity("media_player.fixture_tv", "unavailable", supported_features=128 | 256 | 1 | 4 | 8 | 2048 | 16384,
                   volume_level=0.4, is_volume_muted=False, source_list=["HDMI 1", "HDMI 2"]),
            entity("scene.fixture_ac_on", "unknown"),
            entity("scene.fixture_ac_off", "unknown"),
            entity("camera.fixture_c270", "idle"),
            entity("weather.fixture_home", "rainy", temperature=26.1, temperature_unit="°C"),
            entity("sensor.fixture_uptime", "7.2"),
            entity("sensor.fixture_disk", "28.3"),
        ]
        self.entities = {item["entity_id"]: item for item in devices}
        self.requests = []
        self.service_payloads = []
        self.lock = threading.Lock()
        self.fail_status = None
        self.fail_after_action = False
        self.drop_after_action = False
        self.state_overrides = {}
        self.delay = 0
        self.token = TOKEN
        self.services = {
            "switch": ["turn_on", "turn_off"], "light": ["turn_on", "turn_off"],
            "button": ["press"], "scene": ["turn_on"], "script": ["turn_on"],
            "media_player": ["turn_on", "turn_off", "media_play", "media_pause", "media_stop",
                             "media_previous_track", "media_next_track", "volume_set", "volume_up",
                             "volume_down", "volume_mute", "select_source"],
        }

    def record(self, method, path):
        with self.lock:
            self.requests.append((method, path))

    def action(self, domain, service, body):
        identifier = body.get("entity_id")
        if service not in self.services.get(domain, []) or not identifier or not identifier.startswith(domain + "."):
            return False
        with self.lock:
            target = self.entities.get(identifier)
            if not target:
                return False
            if service == "turn_on" and domain in ("switch", "light", "media_player"):
                target["state"] = "on"
            if service == "turn_off":
                target["state"] = "off"
            if service in ("media_play", "media_pause"):
                target["state"] = "playing" if service == "media_play" else "paused"
            if "brightness_pct" in body:
                target["attributes"]["brightness"] = round(body["brightness_pct"] * 255 / 100)
            for key in ("volume_level", "is_volume_muted", "source", "rgb_color", "color_temp_kelvin"):
                if key in body:
                    target["attributes"][key] = body[key]
        return True


def make_server(address=("127.0.0.1", 0), fixture=None):
    fixture = fixture or Fixture()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def respond(self, status, body, content_type="application/json"):
            data = json.dumps(body).encode() if content_type == "application/json" else body
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def prepare(self):
            path = urlsplit(self.path).path
            fixture.record(self.command, path)
            if fixture.delay:
                time.sleep(fixture.delay)
            if fixture.fail_status:
                self.respond(fixture.fail_status, {"message": "Fixture failure"})
                return None
            if path.startswith("/api/") and self.headers.get("Authorization") != "Bearer " + fixture.token:
                self.respond(401, {"message": "Unauthorized"})
                return None
            return path

        def do_GET(self):
            path = self.prepare()
            if not path:
                return
            if path == "/api/":
                self.respond(200, {"message": "API running."})
            elif path == "/api/states":
                self.respond(200, list(fixture.entities.values()))
            elif path == "/api/services":
                self.respond(200, [{"domain": domain, "services": {service: {} for service in services}}
                                   for domain, services in fixture.services.items()])
            elif path.startswith("/api/states/"):
                identifier = path.removeprefix("/api/states/")
                if identifier in fixture.state_overrides:
                    self.respond(200, fixture.state_overrides[identifier])
                else:
                    item = fixture.entities.get(identifier)
                    self.respond(200 if item else 404, item or {"message": "Not found"})
            elif path == "/api/camera_proxy/camera.fixture_c270":
                self.respond(200, png(), "image/png")
            else:
                self.respond(404, {"message": "Not found"})

        def do_POST(self):
            path = self.prepare()
            if not path:
                return
            raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            if path == "/auth/login_flow":
                self.respond(200, {"flow_id": "fixture-flow"})
            elif path == "/auth/login_flow/fixture-flow":
                self.respond(200, {"type": "create_entry", "result": "fixture-code"})
            elif path == "/auth/token":
                form = parse_qs(raw.decode())
                if form.get("code") == ["fixture-code"] or form.get("refresh_token") == [REFRESH]:
                    self.respond(200, {"access_token": fixture.token, "refresh_token": REFRESH, "expires_in": 1800})
                else:
                    self.respond(400, {"error": "invalid_grant"})
            elif path.startswith("/api/services/"):
                parts = path.split("/")
                try:
                    body = json.loads(raw)
                except ValueError:
                    self.respond(400, {"message": "Invalid JSON"})
                    return
                with fixture.lock:
                    fixture.service_payloads.append((path, body))
                valid = len(parts) == 5 and isinstance(body, dict) and fixture.action(parts[3], parts[4], body)
                if valid and fixture.drop_after_action:
                    self.close_connection = True
                    self.connection.shutdown(socket.SHUT_RDWR)
                    return
                self.respond(503 if valid and fixture.fail_after_action else (200 if valid else 400), [])
            else:
                self.respond(404, {"message": "Not found"})

    return ThreadingHTTPServer(address, Handler), fixture


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8124)
    parser.add_argument("--listen-lan", action="store_true", help="Expose the fixture on the local network")
    args = parser.parse_args()
    server, _ = make_server(("0.0.0.0" if args.listen_lan else "127.0.0.1", args.port))
    print(f"Fixture listening on port {server.server_port}. Any sign-in credentials are accepted.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.server_close()
