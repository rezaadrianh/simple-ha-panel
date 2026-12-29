"""Setup, scoped LAN sessions and read-only discovery around the existing panel."""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from collections import defaultdict, deque
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, build_opener, ProxyHandler

from capabilities import capabilities, clean_tile, private_helper
from ha_discovery import DashboardReader, DiscoveryError, inspect_view, tile_for
from portable import connection_error, write_private
from server import HomeAssistant, NoRedirect, Panel


def password_record(password):
    salt = secrets.token_bytes(24)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 310000)
    return {"salt": salt.hex(), "digest": digest.hex(), "iterations": 310000}


def password_matches(password, record):
    try:
        digest = hashlib.pbkdf2_hmac("sha256", password.encode(),
                                    bytes.fromhex(record["salt"]), record["iterations"])
        return hmac.compare_digest(digest.hex(), record["digest"])
    except (KeyError, ValueError, TypeError):
        return False


class Supervisor:
    def __init__(self, token):
        self.token = token
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    def request(self, path, data=None):
        body = json.dumps(data).encode() if data is not None else None
        req = Request("http://supervisor" + path, data=body,
                      headers={"Authorization": "Bearer " + self.token, "Content-Type": "application/json"})
        with self.opener.open(req, timeout=12) as response:
            result = json.loads(response.read(1024 * 1024))
        if result.get("result") != "ok":
            raise ValueError("Supervisor rejected the request.")
        return result.get("data") or {}

    def configure_port(self, port):
        if not self.token or type(port) is not int or not 1024 <= port <= 65535:
            raise ValueError("Choose a port from 1024 to 65535.")
        info = self.request("/addons/self/info")
        options = dict(info.get("options") or {})
        options["lan_https"] = True
        self.request("/addons/self/options", {"network": {"18443/tcp": port}, "options": options})


class WizardApp:
    def __init__(self, portable, supervisor=None, reader=DashboardReader, standalone=False):
        self.panel = portable
        self.directory = portable.directory
        self.account = self.directory / "panel-user.json"
        self.supervisor = supervisor or Supervisor(os.environ.get("SUPERVISOR_TOKEN", ""))
        self.reader = reader
        self.standalone = standalone
        self.lock = threading.RLock()
        self.sessions = {}
        self.pair = None
        self.lan_listener_ready = False
        self.lan_restart_required = False
        self.attempts = defaultdict(deque)

    def lan_status(self):
        info = self.supervisor.request("/addons/self/info")
        port = (info.get("network") or {}).get("18443/tcp")
        enabled = bool((info.get("options") or {}).get("lan_https"))
        mapped = type(port) is int and 1024 <= port <= 65535
        return {"lan_port":port if mapped else 18443, "lan_enabled":enabled,
                "lan_ready":enabled and mapped and self.lan_listener_ready and not self.lan_restart_required}

    @staticmethod
    def ingress_ok(env):
        return env.get("REMOTE_ADDR") == "172.30.32.2" and bool(env.get("HTTP_X_REMOTE_USER_ID"))

    def rate_ok(self, key):
        now = time.monotonic()
        with self.lock:
            if len(self.attempts) > 1024:
                self.attempts.clear()
            for name in ("global", key):
                q = self.attempts[name]
                while q and q[0] < now - 60:
                    q.popleft()
                if len(q) >= (60 if name == "global" else 5):
                    return False
            self.attempts["global"].append(now)
            self.attempts[key].append(now)
            return True

    def session(self, env):
        cookies = dict(part.strip().split("=", 1) for part in
                       env.get("HTTP_COOKIE", "").split(";") if "=" in part)
        token = cookies.get("shap_session", "")
        with self.lock:
            item = self.sessions.get(token)
            if item and item[1] > time.monotonic():
                return item[0]
            self.sessions.pop(token, None)
        return ""

    def new_session(self, scope, env):
        with self.lock:
            now = time.monotonic()
            self.sessions = {k: v for k, v in self.sessions.items() if v[1] > now}
            if len(self.sessions) >= 256:
                raise ValueError("Too many sessions.")
            token = secrets.token_urlsafe(32)
            self.sessions[token] = (scope, now + (1200 if scope == "setup" else 43200))
        local_http = os.environ.get("PANEL_LOCAL_HTTP") == "1" and env.get("HTTP_X_FORWARDED_PROTO") != "https"
        secure = "" if local_http else "; Secure"
        return ("Set-Cookie", "shap_session=" + token + "; Path=/; HttpOnly; SameSite=Strict" + secure)

    def credentials(self, env, user):
        value = base64.b64encode((user + ":" + self.panel.keys[user]).encode()).decode()
        return dict(env, HTTP_AUTHORIZATION="Basic " + value)

    def source(self, data):
        old = json.loads(self.panel.config.read_text(encoding="utf-8")) if self.panel.config.exists() else {}
        url = (data.get("url") or old.get("url", "")).strip().rstrip("/")
        token = data.get("token") or ""
        if not token and url == old.get("url", "").rstrip("/"):
            token = old.get("token", "")
        return HomeAssistant(url, token)

    def __call__(self, env, start):
        return self.handle(env, start, False)

    def handle(self, env, start, ingress):
        reply = lambda status, value, **kw: Panel.reply(start, status, value, **kw)
        path, method = env.get("PATH_INFO", "/"), env.get("REQUEST_METHOD", "GET")
        if ingress and not self.ingress_ok(env):
            return reply("403 Forbidden", {"error": "Ingress access required."})
        scope = self.session(env) if not ingress else ""
        legacy_admin = self.standalone and not ingress and self.panel.authorized(env, "admin")
        admin = ingress or scope == "setup" or legacy_admin
        if path == "/wizard":
            return reply("302 Found", {}, headers=[("Location", "wizard/")])
        if path == "/wizard/" and method == "GET":
            if not admin:
                if self.standalone:
                    return reply("401 Unauthorized", {"error": "Sign in with the local setup credential."},
                                 headers=[("WWW-Authenticate", 'Basic realm="Simple HA Panel setup"')])
                return reply("302 Found", {}, headers=[("Location", "../pair")])
            page = Path(__file__).with_name("wizard.html").read_bytes()
            return reply("200 OK", page, kind="text/html; charset=utf-8")
        if path in ("/login", "/pair") and method == "GET":
            page = Path(__file__).with_name("login.html").read_text(encoding="utf-8")
            page = page.replace("{{MODE}}", "pair" if path == "/pair" else "login")
            return reply("200 OK", page.encode(), kind="text/html; charset=utf-8")
        if path in ("/auth/login", "/auth/pair", "/auth/logout") or path.startswith("/wizard/api/"):
            if method != "POST" or env.get("HTTP_X_PANEL_REQUEST") != "1" or env.get("CONTENT_TYPE") != "application/json":
                return reply("403 Forbidden", {"error": "Request denied."})
            try:
                size = int(env.get("CONTENT_LENGTH") or 0)
                if not 0 < size <= 100000:
                    raise ValueError("Invalid request size.")
                data = json.loads(env["wsgi.input"].read(size))
                if not isinstance(data, dict):
                    raise ValueError("Invalid request.")
                if path == "/auth/logout":
                    cookie = env.get("HTTP_COOKIE", "")
                    with self.lock:
                        for part in cookie.split(";"):
                            if part.strip().startswith("shap_session="):
                                self.sessions.pop(part.strip().split("=", 1)[1], None)
                    return reply("200 OK", {}, headers=[("Set-Cookie", "shap_session=; Path=/; Max-Age=0; HttpOnly")])
                if path in ("/auth/login", "/auth/pair"):
                    key = env.get("REMOTE_ADDR", "unknown")
                    if not self.rate_ok(key):
                        return reply("429 Too Many Requests", {"error": "Too many attempts. Try again in one minute."})
                    if path == "/auth/pair":
                        with self.lock:
                            if not self.pair or self.pair[1] <= time.monotonic() or not hmac.compare_digest(
                                    str(data.get("code", "")), self.pair[0]):
                                return reply("401 Unauthorized", {"error": "Pairing code is invalid or expired."})
                            self.pair = None
                        cookie = self.new_session("setup", env)
                        return reply("200 OK", {"next": "wizard/"}, headers=[cookie])
                    record = json.loads(self.account.read_text(encoding="utf-8")) if self.account.exists() else {}
                    user, password = data.get("username", ""), data.get("password", "")
                    if (not isinstance(user, str) or not isinstance(password, str) or len(password) > 256
                            or not hmac.compare_digest(user.encode(), str(record.get("username", "")).encode())
                            or not password_matches(password, record.get("password", {}))):
                        return reply("401 Unauthorized", {"error": "Incorrect panel username or password."})
                    return reply("200 OK", {"next": "./"}, headers=[self.new_session("panel", env)])
                if not admin:
                    return reply("403 Forbidden", {"error": "Administrator setup access required."})
                return self.api(path.rsplit("/", 1)[-1], data, env, ingress, reply, start)
            except (OSError, URLError) as error:
                return reply("502 Bad Gateway", {"error": connection_error(error)})
            except (ValueError, TypeError, KeyError, AttributeError, ImportError) as error:
                return reply("400 Bad Request", {"error": str(error) if isinstance(error, DiscoveryError)
                                                else "Check the entered settings and try again."})
        if path == "/" and not self.panel.config.exists():
            if admin:
                return reply("302 Found", {}, headers=[("Location", "wizard/")])
            return reply("302 Found", {}, headers=[("Location", "wizard/" if self.standalone else "login")])
        if not ingress:
            if scope == "setup" and path.startswith("/setup"):
                env = self.credentials(env, "admin")
            elif scope == "panel" and not path.startswith(("/setup", "/demo")):
                env = self.credentials(env, "panel")
            elif self.account.exists():
                if path == "/":
                    return reply("302 Found", {}, headers=[("Location", "login")])
                return reply("401 Unauthorized", {"error": "Sign in to the panel."})
            # Existing installations without a new account keep their Basic credentials.
        else:
            if path.startswith("/setup") or path.startswith("/demo"):
                env = self.credentials(env, "admin")
                env["HTTP_X_PANEL_ADMIN"] = self.panel.keys["admin"]
                env["panel.trusted_setup"] = True
        return self.panel.handle(env, start, ingress)

    def api(self, action, data, env, ingress, reply, start):
        if action == "status":
            config = json.loads(self.panel.config.read_text(encoding="utf-8")) if self.panel.config.exists() else {}
            account = json.loads(self.account.read_text(encoding="utf-8")) if self.account.exists() else {}
            cert = Path("/ssl/simple-ha-panel")
            lan = {"lan_port":18443, "lan_enabled":False, "lan_ready":False}
            if os.environ.get("SUPERVISOR_TOKEN") and ingress:
                lan = self.lan_status()
            return reply("200 OK", {"username": account.get("username", ""), "url": config.get("url", ""),
                "tiles": [clean_tile(t) for t in config.get("tiles", [])], "camera": config.get("camera", ""),
                "haos": bool(os.environ.get("SUPERVISOR_TOKEN")),
                **lan,
                "cert_ready": (cert / "server.crt").is_file() and (cert / "server.key").is_file()})
        if action == "account":
            user, password = data.get("username"), data.get("password")
            if (not isinstance(user, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{3,32}", user)
                    or not isinstance(password, str) or not 12 <= len(password) <= 256):
                raise ValueError("Use a 3–32 character username and a password of at least 12 characters.")
            with self.lock:
                write_private(self.account, {"username": user, "password": password_record(password)})
                self.sessions = {k: v for k, v in self.sessions.items() if v[0] != "panel"}
            return reply("200 OK", {"saved": True})
        if action == "pair-code":
            if not ingress:
                return reply("403 Forbidden", {"error": "Open setup in Home Assistant to create a pairing code."})
            lan = self.lan_status() if os.environ.get("SUPERVISOR_TOKEN") else {"lan_ready":True,"lan_port":18443}
            if not lan["lan_ready"]:
                return reply("409 Conflict", {"error": "LAN HTTPS is not ready. Save the LAN port, restart the app, then open the wizard again."})
            code = secrets.token_urlsafe(16)
            with self.lock:
                self.pair = (code, time.monotonic() + 300)
            return reply("200 OK", {"code": code, "expires_seconds": 300, "lan_port":lan["lan_port"]})
        if action == "finish":
            if not self.panel.config.exists():
                raise ValueError("Save the dashboard first.")
            if not ingress:
                cookie = env.get("HTTP_COOKIE", "")
                with self.lock:
                    for part in cookie.split(";"):
                        if part.strip().startswith("shap_session="):
                            self.sessions.pop(part.strip().split("=", 1)[1], None)
            return reply("200 OK", {"finished": True}, headers=[] if ingress else [
                ("Set-Cookie", "shap_session=; Path=/; Max-Age=0; HttpOnly")])
        if action == "port":
            if not ingress or not os.environ.get("SUPERVISOR_TOKEN"):
                return reply("403 Forbidden", {"error": "Open setup in Home Assistant."})
            if not all((Path("/ssl/simple-ha-panel") / name).is_file() for name in ("server.crt", "server.key")):
                return reply("400 Bad Request", {"error": "Install the LAN certificate and key first."})
            try:
                self.supervisor.configure_port(data.get("port"))
            except (OSError, ValueError):
                return reply("400 Bad Request", {"error": "Could not save the port. Choose an unused port or set LAN HTTPS and the port under the app's Configuration tab."})
            with self.lock:
                self.lan_restart_required = True
                self.pair = None
            return reply("200 OK", {"saved": True, "restart_required": True})
        if action in ("catalog", "dashboards", "views", "registry"):
            source = self.source(data)
            if action == "registry":
                return reply("200 OK", {"registry": self.reader(source).registry()})
            if action == "dashboards":
                return reply("200 OK", {"dashboards": self.reader(source).read()})
            states = source.request("/api/states")
            services = source.request("/api/services")
            if not isinstance(states, list) or not isinstance(services, list):
                raise ValueError("Invalid Home Assistant response.")
            service_set = {d["domain"] + "." + n for d in services for n in d["services"]}
            by_id = {s["entity_id"]: s for s in states}
            def suggestions(ids, group):
                return [tile for entity in ids if entity in by_id
                        for tile in [tile_for(by_id[entity], service_set, group)] if tile]
            if action == "catalog":
                tiles = suggestions(by_id, "Devices")
                supported = {next(iter(t.get("actions", {}).values()), {}).get("entity", t.get("entity")): t
                             for t in tiles}
                return reply("200 OK", {"tiles": tiles, "items": [
                    {"entity": entity, "name": s.get("attributes", {}).get("friendly_name", entity),
                     "supported": entity in supported,
                     "private": private_helper(s),
                     "read_only": entity in supported and supported[entity]["kind"] in {"entity", "sensor"}
                     and not capabilities(s, service_set)} for entity, s in by_id.items()],
                    "cameras": [{"entity": s["entity_id"], "name": s.get("attributes", {}).get("friendly_name", s["entity_id"])}
                                for s in states if s["entity_id"].startswith("camera.")]})
            path = data.get("path")
            if not isinstance(path, str):
                raise ValueError("Select a dashboard.")
            views = self.reader(source).read(path)
            result = []
            for index, view in enumerate(views):
                title = str(view.get("title") or "View " + str(index + 1))[:64]
                mapped = {}
                def representable(entity, service):
                    if entity not in mapped:
                        item = by_id.get(entity)
                        tile = tile_for(item, service_set, title) if item else None
                        bindings = {bound["service"] for bound in tile["actions"].values()} if tile else set()
                        if tile and tile["kind"] in {"entity", "light", "media"}:
                            bindings.update(cap["service"] for cap in capabilities(item, service_set)
                                            if cap["type"] == "button" and not cap.get("requires_code"))
                        mapped[entity] = bindings
                    if service.endswith(".toggle"):
                        domain = service.split(".")[0]
                        return {domain + ".turn_on", domain + ".turn_off"} <= mapped[entity]
                    return service in mapped[entity]
                entities, warnings = inspect_view(view, representable)
                result.append({"title": title, "tiles": suggestions(entities, title), "warnings": warnings})
            return reply("200 OK", {"views": result})
        if action == "save":
            if not self.account.exists():
                return reply("400 Bad Request", {"error": "Save a panel account in the Panel account section first."})
            # Reuse the existing validation and atomic panel swap. No device actions.
            body = json.dumps(data).encode()
            import io
            request = self.credentials(dict(env, PATH_INFO="/setup/save", CONTENT_LENGTH=str(len(body)),
                                            **{"wsgi.input": io.BytesIO(body)}), "admin")
            return self.panel.handle(request, start, ingress=False)
        raise ValueError("Unknown setup action.")
