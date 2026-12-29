"""Small same-origin panel. Demo mode is the default."""
import argparse
import base64
import json
import os
import re
import socket
from socketserver import ThreadingMixIn
import threading
from pathlib import Path
from secrets import compare_digest, token_hex
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from wsgiref.simple_server import WSGIServer, make_server

PAGE = Path(__file__).with_name("index.html")
ENTITY = re.compile(r"(light|script|scene)\.[a-z0-9_]+")
DEMO_TILES = [
    {"name": "Desk Lamp", "entity": "light.desk_lamp"},
    {"name": "Wall Line", "entity": "light.wall_line"},
    {"name": "Gaming Mode", "entity": "script.mode_gaming"},
]


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def tiles_from(path):
    tiles = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(tiles, list) or not 1 <= len(tiles) <= 20:
        raise ValueError("Configure between 1 and 20 tiles.")
    for tile in tiles:
        if not isinstance(tile, dict):
            raise ValueError("Each tile needs a name and entity.")
        name, entity = tile.get("name"), tile.get("entity")
        if not isinstance(name, str) or not name.strip() or len(name) > 64:
            raise ValueError("Each tile needs a display name of up to 64 characters.")
        if not isinstance(entity, str) or not ENTITY.fullmatch(entity):
            raise ValueError("Supported entities are light, script and scene.")
    if len({tile["entity"] for tile in tiles}) != len(tiles):
        raise ValueError("Choose a unique entity for each tile.")
    return tiles


class Demo:
    def __init__(self):
        self.states = {"light.desk_lamp": "off", "light.wall_line": "off", "script.mode_gaming": "off"}

    def state(self, entity):
        return self.states[entity]

    def act(self, entity, action):
        if entity.startswith("light."):
            self.states[entity] = "on" if action == "turn_on" else "off"
        elif entity == "script.mode_gaming":
            self.states.update({"light.desk_lamp": "on", "light.wall_line": "on"})


class HomeAssistant:
    def __init__(self, url, token):
        parts = urlsplit(url)
        if (parts.scheme not in {"http", "https"} or not parts.hostname or parts.username
                or parts.password or parts.query or parts.fragment or parts.path not in {"", "/"}):
            raise ValueError("PANEL_HA_URL must be an HTTP or HTTPS origin.")
        if not token:
            raise ValueError("Set PANEL_HA_TOKEN on the server.")
        self.url = url.rstrip("/")
        self.token = token
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    def request(self, path, data=None):
        headers = {"Authorization": "Bearer " + self.token, "Content-Type": "application/json"}
        body = json.dumps(data).encode() if data is not None else None
        with self.opener.open(Request(self.url + path, data=body, headers=headers), timeout=3) as reply:
            limit = 16 * 1024 * 1024
            raw = reply.read(limit + 1)
            if len(raw) > limit:
                raise ValueError("Home Assistant response too large.")
            return json.loads(raw)

    def state(self, entity):
        try:
            result = self.request("/api/states/" + entity)
        except HTTPError as error:
            if error.code == 404:
                return "unavailable"
            raise
        if (not isinstance(result, dict) or result.get("entity_id") != entity
                or not isinstance(result.get("state"), str)):
            raise ValueError("Unexpected state response")
        return result["state"]

    def reported_state(self, entity):
        # The template endpoint serializes the current state object. REST state
        # responses may retain an older serialized last_reported value.
        import re
        if not re.fullmatch(r"(binary_sensor|sensor)\.[a-z0-9_]+", entity):
            raise ValueError("Invalid feedback entity.")
        template = (
            "{% set s = states['" + entity + "'] %}"
            "{{ {'entity_id': '" + entity + "', 'state': s.state, "
            "'last_reported': s.last_reported.isoformat()} | to_json if s is not none else '{}' }}"
        )
        result = self.request("/api/template", {"template": template})
        if (not isinstance(result, dict) or result.get("entity_id") != entity
                or not isinstance(result.get("state"), str)
                or not isinstance(result.get("last_reported"), str)):
            raise ValueError("Invalid feedback response.")
        return result

    def camera_frame(self, entity):
        request = Request(self.url + "/api/camera_proxy/" + entity,
                          headers={"Authorization": "Bearer " + self.token})
        with self.opener.open(request, timeout=4) as response:
            limit = 2 * 1024 * 1024
            kind = response.headers.get_content_type()
            data = response.read(limit + 1)
        signatures = {"image/jpeg": b"\xff\xd8\xff", "image/png": b"\x89PNG\r\n\x1a\n"}
        if kind not in signatures or not data.startswith(signatures[kind]) or len(data) > limit:
            raise ValueError("Invalid camera frame.")
        return kind, data

    def act(self, entity, action):
        domain = entity.split(".", 1)[0]
        self.request("/api/services/" + domain + "/" + action, {"entity_id": entity})


class Panel:
    def __init__(self, source, tiles, password=None):
        self.source = source
        self.tiles = tiles
        self.password = password
        self.lock = threading.Lock()

    def authorized(self, environ):
        if self.password is None:
            return True
        expected = b"Basic " + base64.b64encode(("panel:" + self.password).encode())
        return compare_digest(environ.get("HTTP_AUTHORIZATION", "").encode(), expected)

    @staticmethod
    def reply(start, status, value, kind="application/json", headers=()):
        data = json.dumps(value, ensure_ascii=True).encode() if kind == "application/json" else value
        ingress = os.environ.get("PANEL_INGRESS") == "1"
        start(status, [
            ("Content-Type", kind), ("Content-Length", str(len(data))),
            ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"),
            ("X-Frame-Options", "SAMEORIGIN" if ingress else "DENY"), ("Referrer-Policy", "no-referrer"),
            ("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; "
             "style-src 'unsafe-inline'; connect-src 'self'; img-src 'self' blob:; frame-ancestors "
             + ("'self'" if ingress else "'none'")),
            *headers,
        ])
        return [data]

    def state(self):
        tiles = []
        for index, tile in enumerate(self.tiles):
            try:
                state = self.source.state(tile["entity"])
            except (URLError, OSError, ValueError):
                state = "unavailable"
            toggle = tile["entity"].startswith("light.")
            tiles.append({"id": index, "name": tile["name"], "state": state,
                          "toggle": toggle, "group": "Demo", "kind": "light" if toggle else "scene",
                          "actions": [{"id": name, "enabled": True}
                                      for name in (("on", "off") if toggle else ("run",))]})
        return {"demo": self.password is None, "connected": True, "tiles": tiles}

    def action(self, payload):
        if not isinstance(payload, dict) or type(payload.get("id")) is not int:
            return "400 Bad Request", {"error": "Invalid tile."}
        index = payload["id"]
        if not 0 <= index < len(self.tiles):
            return "404 Not Found", {"error": "Tile not found."}
        entity = self.tiles[index]["entity"]
        expected = payload.get("state")
        if not self.lock.acquire(blocking=False):
            return "409 Conflict", {"error": "Another action is being sent."}
        try:
            actual = self.source.state(entity)
            if actual == "unavailable":
                return "409 Conflict", {"error": "Entity unavailable."}
            action = "turn_on"
            if entity.startswith("light."):
                if actual not in {"on", "off"} or actual != expected:
                    return "409 Conflict", {"error": "State changed. Check the current state."}
                if actual == "on":
                    action = "turn_off"
            self.source.act(entity, action)
            return "200 OK", {"accepted": True}
        except (URLError, OSError, ValueError):
            return "502 Bad Gateway", {"error": "Outcome uncertain. Check the state before trying again."}
        finally:
            self.lock.release()

    def __call__(self, environ, start):
        path, method = environ["PATH_INFO"], environ["REQUEST_METHOD"]
        if not self.authorized(environ):
            return self.reply(start, "401 Unauthorized", {"error": "Sign in as panel."},
                              headers=[("WWW-Authenticate", 'Basic realm="Home Panel"')])
        if path == "/" and method == "GET":
            return self.reply(start, "200 OK", PAGE.read_bytes(), "text/html; charset=utf-8")
        if path == "/api/state" and method == "GET":
            return self.reply(start, "200 OK", self.state())
        if path.startswith("/api/forecast/") and method == "GET" and hasattr(self, "weather_forecast"):
            rows = self.weather_forecast(path[len("/api/forecast/"):])
            if rows is not None:
                return self.reply(start, "200 OK", {"forecast": rows})
            return self.reply(start, "404 Not Found", {"error": "Weather tile not found."})
        if path == "/api/request-id" and method == "POST":
            if environ.get("HTTP_X_PANEL_REQUEST") != "1" or environ.get("CONTENT_TYPE") != "application/json":
                return self.reply(start, "403 Forbidden", {"error": "Request denied."})
            return self.reply(start, "200 OK", {"id": token_hex(16)})
        if path == "/api/camera" and method == "GET" and getattr(self, "camera_entity", ""):
            try:
                kind, frame = self.camera_frame()
            except (OSError, URLError, ValueError):
                return self.reply(start, "503 Service Unavailable", {"error": "Camera unavailable."})
            return self.reply(start, "200 OK", frame, kind)
        if path in {"/api/action", "/api/confirm"} and method == "POST":
            if os.environ.get("PANEL_CONTROL_READ_ONLY") == "1":
                return self.reply(start, "403 Forbidden", {"error": "Panel controls are disabled."})
            if environ.get("HTTP_X_PANEL_REQUEST") != "1" or environ.get("CONTENT_TYPE") != "application/json":
                return self.reply(start, "403 Forbidden", {"error": "Request denied."})
            try:
                length = int(environ.get("CONTENT_LENGTH") or "0")
                if not 1 <= length <= 8192:
                    raise ValueError
                payload = json.loads(environ["wsgi.input"].read(length))
            except (ValueError, UnicodeError):
                return self.reply(start, "400 Bad Request", {"error": "Invalid request data."})
            if path == "/api/confirm":
                if not hasattr(self, "challenge"):
                    return self.reply(start, "404 Not Found", {"error": "Page not found."})
                status, result = self.challenge(payload)
            else:
                status, result = self.action(payload)
            return self.reply(start, status, result)
        return self.reply(start, "404 Not Found", {"error": "Page not found."})


def create_live_app():
    from live_panel import create_app
    return create_app()


class DemoServer(ThreadingMixIn, WSGIServer):
    """Let a browser preconnect without holding up requests on other sockets."""

    daemon_threads = True
    allow_reuse_address = False

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(8)
        return connection, address


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Serve the mock panel with no Home Assistant connection.")
    parser.add_argument("--listen", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8086)
    args = parser.parse_args()
    with make_server(args.listen, args.port, Panel(Demo(), DEMO_TILES), server_class=DemoServer) as server:
        print(f"Mock panel on port {args.port}.", flush=True)
        server.serve_forever()
