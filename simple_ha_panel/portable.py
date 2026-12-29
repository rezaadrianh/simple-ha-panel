"""Portable setup and application host for Simple HA Panel."""
import base64
import json
import os
import secrets
import ssl
import threading
from contextlib import contextmanager, nullcontext
from pathlib import Path
from urllib.error import HTTPError, URLError

from live_panel import Ledger, LivePanel, MEDIA_ACTIONS
from capabilities import clean_tile
from server import DEMO_TILES, Demo, HomeAssistant, Panel


REQUIRED_ACTIONS = {
    "pc": {"wake", "shutdown"}, "wake": {"wake"}, "outlet": {"on", "off"},
    "scenes": {"on", "off"}, "scene": {"run"},
}


class SetupError(ValueError):
    pass


def connection_error(error):
    if isinstance(error, HTTPError):
        if error.code in (401, 403):
            return "Home Assistant rejected the token or its permissions."
        if 300 <= error.code < 400:
            return "Home Assistant redirected the request. Enter its final origin."
        return "Home Assistant returned HTTP " + str(error.code) + "."
    if isinstance(getattr(error, "reason", error), ssl.SSLError):
        return "TLS verification failed. Check the server certificate and trust store."
    return "Cannot reach Home Assistant. Check the URL, network and server."


def write_private(path, value):
    temporary = path.with_suffix(".tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2)
    os.replace(temporary, path)


class Portable:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.keys = json.loads((self.directory / "access.json").read_text(encoding="utf-8"))
        self.config = self.directory / "config.json"
        self.lock = threading.RLock()
        self.gate = threading.Condition()
        self.active = 0
        self.changing = False
        self.demo = Panel(Demo(), DEMO_TILES)
        self.panel = None
        if self.config.exists():
            self.panel = self.build(json.loads(self.config.read_text(encoding="utf-8")))

    def build(self, config):
        from live_panel import load_tiles
        tiles_path = self.directory / ("validation-" + secrets.token_hex(12) + ".json")
        write_private(tiles_path, config["tiles"])
        try:
            tiles = load_tiles(tiles_path)
        finally:
            tiles_path.unlink(missing_ok=True)
        return LivePanel(HomeAssistant(config["url"], config["token"]), tiles,
                         self.keys["panel"], Ledger(self.directory / "power.sqlite3"),
                         camera_entity=config.get("camera", ""), revision=secrets.token_urlsafe(24))

    @contextmanager
    def exclusive_panel(self):
        # Setup writes are serialized by self.lock. Drain existing requests
        # before replacing the panel; reject new requests during the swap.
        with self.gate:
            self.changing = True
            while self.active:
                self.gate.wait()
        try:
            yield
        finally:
            with self.gate:
                self.changing = False
                self.gate.notify_all()

    def authorized(self, environ, user, ingress=False):
        if user == "admin" and ingress:
            return secrets.compare_digest(environ.get("HTTP_X_PANEL_ADMIN", "").encode(),
                                          self.keys["admin"].encode())
        expected = "Basic " + base64.b64encode(
            (user + ":" + self.keys[user]).encode()).decode()
        return secrets.compare_digest(environ.get("HTTP_AUTHORIZATION", ""), expected)

    def __call__(self, environ, start):
        return self.handle(environ, start, os.environ.get("PANEL_INGRESS") == "1")

    def handle(self, environ, start, ingress):
        if ingress:
            if environ.get("REMOTE_ADDR") != "172.30.32.2" or not environ.get("HTTP_X_REMOTE_USER_ID"):
                return Panel.reply(start, "403 Forbidden", {"error": "Ingress access required."})
        path = environ.get("PATH_INFO", "/")
        setup = path.startswith("/setup/") or path == "/setup"
        demo = path == "/demo" or path.startswith("/demo/")
        if setup or demo:
            ingress_page = ingress and (demo or (path in {"/setup", "/setup/"} and environ["REQUEST_METHOD"] == "GET"))
            if not ingress_page and not self.authorized(environ, "admin", ingress):
                if ingress:
                    return Panel.reply(start, "403 Forbidden", {"error": "Admin sign-in required."})
                return Panel.reply(start, "401 Unauthorized", {"error": "Admin sign-in required."},
                                   headers=[("WWW-Authenticate", 'Basic realm="Simple HA Panel setup"')])
        if demo:
            if path == "/demo":
                return Panel.reply(start, "302 Found", {}, headers=[("Location", "demo/")])
            return self.demo(dict(environ, PATH_INFO=path[len("/demo"):]), start)
        if setup:
            if path == "/setup":
                return Panel.reply(start, "302 Found", {}, headers=[("Location", "setup/")])
            if path == "/setup/" and environ["REQUEST_METHOD"] == "GET":
                page = Path(__file__).with_name("setup.html").read_text(encoding="utf-8")
                if ingress and not environ.get("panel.trusted_setup"):
                    page = page.replace('data-ingress="0"', 'data-ingress="1"')
                return Panel.reply(start, "200 OK", page.encode(), "text/html; charset=utf-8")
            if path == "/setup/config" and environ["REQUEST_METHOD"] == "GET":
                with self.lock:
                    config = json.loads(self.config.read_text(encoding="utf-8")) if self.config.exists() else {}
                return Panel.reply(start, "200 OK", {"url": config.get("url", ""),
                    "tiles": [clean_tile(t) for t in config.get("tiles", [])],
                    "camera": config.get("camera", "")})
            if path in {"/setup/discover", "/setup/save"} and environ["REQUEST_METHOD"] == "POST":
                if environ.get("HTTP_X_PANEL_REQUEST") != "1" or environ.get("CONTENT_TYPE") != "application/json":
                    return Panel.reply(start, "403 Forbidden", {"error": "Request denied."})
                try:
                    length = int(environ.get("CONTENT_LENGTH") or 0)
                    if not 0 < length <= 100000:
                        raise SetupError("Invalid request size.")
                    data = json.loads(environ["wsgi.input"].read(length))
                    if not isinstance(data, dict):
                        raise SetupError("Expected a setup object.")
                    with self.lock:
                        old = json.loads(self.config.read_text(encoding="utf-8")) if self.config.exists() else {}
                        url = (data.get("url") or old.get("url", "")).strip().rstrip("/")
                        token = data.get("token") or ""
                        if not token:
                            if not old or url != old.get("url", "").rstrip("/"):
                                raise SetupError("Enter a token for this Home Assistant address.")
                            token = old.get("token", "")
                        source = HomeAssistant(url, token)
                        if path.endswith("discover"):
                            states = source.request("/api/states")
                            services = source.request("/api/services")
                            if not isinstance(states, list) or not isinstance(services, list):
                                raise SetupError("Unexpected Home Assistant discovery response.")
                            return Panel.reply(start, "200 OK", {"states": [
                                {"entity": s["entity_id"],
                                 "name": s.get("attributes", {}).get("friendly_name", s["entity_id"]),
                                 "features": s.get("attributes", {}).get("supported_features", 0),
                                 "source_list": bool(s.get("attributes", {}).get("source_list")),
                                 "muted": type(s.get("attributes", {}).get("is_volume_muted")) is bool,
                                 "brightness": LivePanel.supports_brightness(s)}
                                for s in states], "media_actions": MEDIA_ACTIONS, "services": [
                                    d["domain"] + "." + n for d in services for n in d["services"]]})
                        if not isinstance(data.get("tiles"), list) or not all(isinstance(t, dict) for t in data["tiles"]):
                            raise SetupError("Tiles must be a list of objects.")
                        with self.exclusive_panel(), self.panel.lock if self.panel else nullcontext():
                            if self.panel and self.panel.ledger.pending():
                                raise SetupError("Resolve pending power actions before changing settings.")
                            states = {s["entity_id"] for s in source.request("/api/states")}
                            services = {d["domain"] + "." + name for d in source.request("/api/services")
                                        for name in d["services"]}
                            clean_tiles = [clean_tile(t) for t in data["tiles"]]
                            for tile in clean_tiles:
                                actions = tile.get("actions", {})
                                if not isinstance(actions, dict):
                                    raise SetupError("Tile actions must be an object.")
                                kind = tile.get("kind")
                                required = REQUIRED_ACTIONS.get(kind, set())
                                if required - actions.keys():
                                    raise SetupError("Map every required action for " + str(kind) + " tiles.")
                                if kind in {"pc", "wake", "outlet"} and not tile.get("feedback"):
                                    raise SetupError("Select an independent power feedback sensor.")
                                for binding in actions.values():
                                    if binding["entity"] not in states or binding["service"] not in services:
                                        raise SetupError("Unknown action target or service.")
                                for entity in (tile.get("entity"), tile.get("feedback")):
                                    if entity and entity not in states:
                                        raise SetupError("Unknown entity.")
                            camera = data.get("camera", "")
                            if camera and camera not in states:
                                raise SetupError("Unknown camera.")
                            config = {"url": url, "token": token, "tiles": clean_tiles, "camera": camera}
                            candidate = self.build(config)
                            write_private(self.config, config)
                            self.panel = candidate
                        return Panel.reply(start, "200 OK", {"saved": True})
                except SetupError as error:
                    return Panel.reply(start, "400 Bad Request", {"error": str(error)})
                except (OSError, URLError) as error:
                    return Panel.reply(start, "502 Bad Gateway", {"error": connection_error(error)})
                except (ValueError, KeyError, TypeError, AttributeError):
                    return Panel.reply(start, "400 Bad Request", {"error": "Check the URL, tile mappings and entity services."})
            return Panel.reply(start, "404 Not Found", {})
        with self.gate:
            if self.changing:
                return Panel.reply(start, "503 Service Unavailable", {"error": "Configuration is changing."})
            panel = self.panel
            if panel is None:
                if path == "/":
                    return Panel.reply(start, "302 Found", {}, headers=[("Location", "setup/")])
                return Panel.reply(start, "503 Service Unavailable", {"error": "Complete setup first."})
            self.active += 1
        try:
            if (os.environ.get("PANEL_CONTROL_READ_ONLY") == "1"
                    and environ["REQUEST_METHOD"] == "POST"):
                return Panel.reply(start, "403 Forbidden", {"error": "Panel controls are disabled."})
            if ingress:
                # The Supervisor has already authenticated this request.
                credentials = ("panel:" + self.keys["panel"]).encode()
                environ = dict(environ, HTTP_AUTHORIZATION="Basic " + base64.b64encode(credentials).decode())
            return panel(environ, start)
        finally:
            with self.gate:
                self.active -= 1
                self.gate.notify_all()


def create_app():
    from wizard_app import WizardApp
    return WizardApp(Portable(os.environ.get("PANEL_DATA_DIR", "data")), standalone=True)
