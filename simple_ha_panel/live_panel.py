"""Authenticated Home Assistant panel with explicit, server-side action bindings."""
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError

from capabilities import ENTITY_ID, SECURE_ACTIONS, action_data, capabilities, target_of, private_helper, clean_tile, finite_number
from server import HomeAssistant, Panel

ENTITY = re.compile(r"[a-z][a-z0-9_]*\.[a-z0-9_]+")
POWER = {"pc", "wake", "outlet"}
CONFIRM = POWER | {"button"}
BRIGHTNESS_MODES = {"brightness", "color_temp", "hs", "rgb", "rgbw", "rgbww", "white", "xy"}
MEDIA_ACTIONS = {
    "on": ("turn_on", 128), "off": ("turn_off", 256), "play": ("media_play", 16384),
    "pause": ("media_pause", 1), "stop": ("media_stop", 4096), "previous": ("media_previous_track", 16),
    "next": ("media_next_track", 32), "mute": ("volume_mute", 8), "volume_up": ("volume_up", 1024),
    "volume_down": ("volume_down", 1024), "source": ("select_source", 2048),
}
MEDIA_ACTIVE = {"on", "idle", "playing", "paused", "buffering"}
ALLOWED = {
    "light": {"light.turn_on", "light.turn_off"},
    "switch": {"switch.turn_on", "switch.turn_off"},
    "automation": {"automation.turn_on", "automation.turn_off"},
    "sensor": set(),
    "pc": {"switch.turn_on", "switch.turn_off", "button.press", "script.turn_on", "scene.turn_on"},
    "wake": {"switch.turn_on", "button.press", "script.turn_on", "scene.turn_on"},
    "outlet": {"switch.turn_on", "switch.turn_off"},
    "scene": {"scene.turn_on", "script.turn_on"},
    "button": {"button.press", "input_button.press"},
    "scenes": {"scene.turn_on", "script.turn_on"},
    "media": {"media_player." + service for service, _ in MEDIA_ACTIONS.values()},
    "entity": set(),
}
def load_tiles(path):
    tiles = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(tiles, list) or not 1 <= len(tiles) <= 200:
        raise ValueError("Configure 1–200 tiles.")
    ids, targets, feedback = set(), set(), set()
    tiles = [clean_tile(tile) for tile in tiles]
    for tile in tiles:
        if not isinstance(tile, dict) or tile.get("kind") not in ALLOWED:
            raise ValueError("Invalid tile kind.")
        if not re.fullmatch(r"[a-z0-9_-]{1,64}", str(tile.get("id", ""))) or tile["id"] in ids:
            raise ValueError("Tile IDs must be unique.")
        ids.add(tile["id"])
        if not isinstance(tile.get("name"), str) or not 1 <= len(tile["name"].strip()) <= 64:
            raise ValueError("Invalid tile name.")
        if not isinstance(tile.get("group"), str) or not 1 <= len(tile["group"]) <= 64:
            raise ValueError("Invalid group.")
        if tile.get("status_role") not in (None, "computer", "server", "none"):
            raise ValueError("Invalid status role.")
        if (tile.get("status_role") in {"computer", "server"}
                and tile["kind"] not in {"pc", "wake", "sensor"}):
            raise ValueError("Status roles require a computer or sensor tile.")
        actions = tile.get("actions", {})
        if not isinstance(actions, dict):
            raise ValueError("Invalid actions.")
        names = {"light": {"on", "off"}, "switch": {"on", "off"},
                 "automation": {"on", "off"}, "sensor": set(),
                 "pc": {"wake", "shutdown"}, "wake": {"wake"}, "outlet": {"on", "off"},
                 "scene": {"run"}, "button": {"run"}, "scenes": {"on", "off"},
                 "media": MEDIA_ACTIONS.keys(), "entity": set()}
        if not set(actions) <= names[tile["kind"]]:
            raise ValueError("Actions do not match tile kind.")
        if "brightness" in tile and (type(tile["brightness"]) is not bool or tile["kind"] != "light"
                                     or "on" not in actions):
            raise ValueError("Brightness requires a light with an on action.")
        tile_targets = set()
        for name, binding in actions.items():
            if not isinstance(binding, dict):
                raise ValueError("Invalid binding.")
            entity, service = binding.get("entity", ""), binding.get("service", "")
            if not ENTITY.fullmatch(entity) or service not in ALLOWED[tile["kind"]]:
                raise ValueError("Invalid entity or service.")
            if entity.split(".")[0] != service.split(".")[0]:
                raise ValueError("Service domain must match entity.")
            if entity in targets:
                raise ValueError("Action targets must be unique.")
            if tile["kind"] == "media":
                expected = MEDIA_ACTIONS[name][0]
            elif tile["kind"] == "scenes":
                expected = "turn_on"
            elif tile["kind"] == "button":
                expected = "press"
            else:
                expected = {"on": "turn_on", "off": "turn_off", "run": "turn_on",
                            "wake": {"press", "turn_on"}, "shutdown": {"press", "turn_on", "turn_off"}}[name]
            if service.split(".")[1] not in (expected if isinstance(expected, set) else {expected}):
                raise ValueError("Action name does not match service.")
            tile_targets.add(entity)
        targets.update(tile_targets)
        if tile["kind"] in {"light", "switch", "automation", "outlet", "media"} and len(tile_targets) > 1:
            raise ValueError("A device tile must use one entity.")
        if tile["kind"] == "entity":
            if not isinstance(tile.get("entity"), str) or not ENTITY_ID.fullmatch(tile["entity"]):
                raise ValueError("Read-only or capability tiles require an entity.")
            if tile["entity"] in targets:
                raise ValueError("Duplicate entity.")
            targets.add(tile["entity"])
        elif tile["kind"] == "sensor":
            if not re.fullmatch(r"(binary_sensor|sensor)\.[a-z0-9_]+", str(tile.get("entity", ""))):
                raise ValueError("Read-only tiles require a sensor.")
        elif "entity" in tile and (len(tile_targets) != 1 or tile["entity"] not in tile_targets):
            raise ValueError("Tile entity must match its action target.")
        # A toggle can share its target across its two actions.
        sensor = tile.get("feedback", "")
        if sensor:
            if not ENTITY.fullmatch(sensor):
                raise ValueError("Invalid feedback entity.")
            feedback.add(sensor)
        if tile["kind"] in {"pc", "wake", "outlet"} and not sensor and actions:
            raise ValueError("Power controls require independent feedback.")
        if tile["kind"] in {"pc", "outlet"} and sensor and not sensor.startswith("binary_sensor."):
            raise ValueError("Power feedback must be a binary sensor.")
        if tile["kind"] == "wake" and sensor and not sensor.startswith(("binary_sensor.", "sensor.")):
            raise ValueError("Wake feedback must be a sensor.")
    if targets & feedback:
        raise ValueError("Feedback cannot be an action target.")
    return tiles


class Ledger:
    """Persist intent before sending, including across process restarts."""
    def __init__(self, path):
        self.path = str(path)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS actions (
                id TEXT PRIMARY KEY, tile TEXT NOT NULL, kind TEXT NOT NULL,
                feedback TEXT, expected TEXT, created REAL NOT NULL, status TEXT NOT NULL)""")
            db.execute("CREATE TABLE IF NOT EXISTS protected_outlets (entity TEXT PRIMARY KEY)")

    def protect_outlets(self, tiles):
        with closing(sqlite3.connect(self.path)) as db, db:
            for tile in tiles:
                if tile["kind"] == "outlet":
                    for binding in tile.get("actions", {}).values():
                        db.execute("INSERT OR IGNORE INTO protected_outlets VALUES (?)", (binding["entity"],))
            protected = {row[0] for row in db.execute("SELECT entity FROM protected_outlets")}
            for tile in tiles:
                if tile["kind"] != "outlet" and (tile.get("entity") in protected or any(
                        binding["entity"] in protected for binding in tile.get("actions", {}).values())):
                    raise ValueError("A protected outlet cannot be assigned to another tile.")

    def pending(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            return db.execute("SELECT id,tile,kind,feedback,expected,created,status FROM actions "
                              "WHERE kind IN ('pc','wake','outlet') AND status='pending'").fetchall()

    def reserve(self, request_id, tile, feedback, expected):
        with closing(sqlite3.connect(self.path)) as db, db:
            try:
                db.execute("BEGIN IMMEDIATE")
                if tile["kind"] in POWER and db.execute(
                    "SELECT 1 FROM actions WHERE kind IN ('pc','wake','outlet') AND status='pending' LIMIT 1"
                ).fetchone():
                    return False
                db.execute("INSERT INTO actions VALUES (?,?,?,?,?,?,?)",
                           (request_id, tile["id"], tile["kind"], feedback, expected, time.time(),
                            "pending" if tile["kind"] in POWER else "sent"))
            except sqlite3.IntegrityError:
                return False
        return True

    def finish(self, request_id, status):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE actions SET status=? WHERE id=?", (status, request_id))


class LivePanel(Panel):
    def __init__(self, source, tiles, password, ledger, max_report_age=180, camera_entity="", revision=None):
        super().__init__(source, tiles, password)
        self.ledger = ledger
        self.ledger.protect_outlets(tiles)
        self.max_report_age = max_report_age
        self.challenges = {}
        self.service_cache = (0, set())
        self.forecast_cache = {}
        self.forecast_lock = threading.Lock()
        if camera_entity and not re.fullmatch(r"camera\.[a-z0-9_]+", camera_entity):
            raise ValueError("Invalid camera entity.")
        self.camera_entity = camera_entity
        self.revision = revision

    def camera_frame(self):
        if not self.camera_entity:
            raise ValueError("No camera configured.")
        return self.source.camera_frame(self.camera_entity)

    def weather_forecast(self, tile_id):
        tile = next((tile for tile in self.tiles if tile["id"] == tile_id), None)
        entity = target_of(tile) if tile else ""
        if not ENTITY_ID.fullmatch(entity) or not entity.startswith("weather."):
            return None
        with self.forecast_lock:
            now = time.monotonic()
            cached = self.forecast_cache.get(entity)
            if cached and now < cached[0]:
                return cached[1]
            forecast = []
            try:
                response = self.source.request("/api/services/weather/get_forecasts?return_response",
                                               {"entity_id": entity, "type": "daily"})
                rows = response["service_response"][entity]["forecast"]
                if isinstance(rows, list):
                    for row in rows[:5]:
                        if not isinstance(row, dict):
                            continue
                        stamp = row.get("datetime")
                        if not isinstance(stamp, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", stamp[:10]):
                            continue
                        condition = row.get("condition")
                        forecast.append({
                            "date": stamp[:10],
                            "condition": condition[:32] if isinstance(condition, str) else "",
                            "high": row["temperature"] if finite_number(row.get("temperature")) else None,
                            "low": row["templow"] if finite_number(row.get("templow")) else None,
                        })
            except (OSError, ValueError, TypeError, KeyError):
                pass
            self.forecast_cache[entity] = (now + (1800 if forecast else 300), forecast)
            return forecast

    @staticmethod
    def supports_brightness(item):
        modes = item.get("attributes", {}).get("supported_color_modes")
        return isinstance(modes, list) and any(mode in BRIGHTNESS_MODES for mode in modes if isinstance(mode, str))

    def services(self, fresh=False):
        when, services = self.service_cache
        if fresh or time.monotonic() - when > 60:
            data = self.source.request("/api/services")
            if not isinstance(data, list):
                raise ValueError("Invalid services response")
            services = {item["domain"] + "." + name for item in data
                        if isinstance(item, dict) and isinstance(item.get("domain"), str)
                        and isinstance(item.get("services"), dict) for name in item["services"]}
            self.service_cache = (time.monotonic(), services)
        return services

    @staticmethod
    def valid_state(item, entity):
        return (isinstance(item, dict) and item.get("entity_id") == entity
                and isinstance(item.get("state"), str) and isinstance(item.get("attributes"), dict))

    def read(self, entity):
        item = self.source.request("/api/states/" + entity)
        if not self.valid_state(item, entity):
            raise ValueError("Invalid entity response")
        return item

    @staticmethod
    def reported_state(item, max_report_age=180):
        # last_reported advances on reports even when the value stays unchanged.
        reported = item.get("last_reported")
        try:
            stamp = datetime.fromisoformat(reported.replace("Z", "+00:00"))
            age = (datetime.now(timezone.utc) - stamp).total_seconds()
        except (AttributeError, TypeError, ValueError):
            return "unknown"
        if not 0 <= age <= max_report_age:
            return "unknown"
        return {"on": "on", "off": "off", "online": "on", "offline": "off"}.get(item.get("state"), "unknown")

    def feedback_state(self, entity):
        return self.reported_state(self.feedback_item(entity), self.max_report_age)

    def feedback_item(self, entity):
        if entity.startswith(("binary_sensor.", "sensor.")):
            return self.source.reported_state(entity)
        return self.read(entity)

    def reconcile(self):
        for request_id, _, _, feedback, expected, created, _ in self.ledger.pending():
            try:
                item = self.feedback_item(feedback)
                reported = item.get("last_reported")
                if not isinstance(reported, str):
                    continue
                stamp = datetime.fromisoformat(reported.replace("Z", "+00:00")).timestamp()
                if stamp > created and self.reported_state(item, self.max_report_age) == expected:
                    self.ledger.finish(request_id, "confirmed")
            except (OSError, URLError, ValueError, OverflowError, TypeError):
                pass

    @staticmethod
    def available(tile, name, states, services):
        binding = tile.get("actions", {}).get(name)
        if not binding or binding["service"] not in services:
            return False
        item = states.get(binding["entity"], {})
        if not LivePanel.valid_state(item, binding["entity"]) or item["state"] == "unavailable":
            return False
        # Stateless buttons and scenes commonly have no previous activation time.
        if item["state"] == "unknown" and not (
                tile["kind"] in {"button", "scene", "scenes"} and
                binding["entity"].split(".")[0] in {"button", "input_button", "scene", "script"}):
            return False
        if tile["kind"] in {"light", "switch", "automation", "outlet"} and item["state"] not in {"on", "off"}:
            return False
        if tile["kind"] == "media":
            # Home Assistant MediaPlayerEntityFeature bit flags.
            feature = MEDIA_ACTIONS[name][1]
            flags = item["attributes"].get("supported_features", 0)
            if not isinstance(flags, int) or not flags & feature:
                return False
            if name == "on":
                return item["state"] in {"off", "standby"}
            if item["state"] not in MEDIA_ACTIVE:
                return False
            if name == "source" and not item["attributes"].get("source_list"):
                return False
            if name == "source" and not isinstance(item["attributes"]["source_list"], list):
                return False
            if name == "mute" and type(item["attributes"].get("is_volume_muted")) is not bool:
                return False
        return True

    def state(self):
        try:
            data = self.source.request("/api/states")
            if not isinstance(data, list):
                raise ValueError("Invalid states response")
            states = {item["entity_id"]: item for item in data
                      if isinstance(item, dict) and isinstance(item.get("entity_id"), str)}
            services = self.services()
        except (OSError, URLError, ValueError):
            states, services = {}, set()
        if states:
            feedback_entities = {tile["feedback"] for tile in self.tiles if tile.get("feedback")}
            feedback_entities.update(tile["entity"] for tile in self.tiles
                                     if tile["kind"] == "sensor" and tile.get("status_role") in {"computer", "server"})
            for entity in feedback_entities:
                try:
                    states[entity] = self.feedback_item(entity)
                except (OSError, URLError, ValueError):
                    states.pop(entity, None)
        with self.lock:
            self.reconcile()
            pending = self.ledger.pending()
        result = []
        for tile in self.tiles:
            entity = target_of(tile)
            state = states.get(entity, {}).get("state", "unknown")
            if tile["kind"] == "sensor" and tile.get("status_role") in {"computer", "server"} and state in {"on", "off"}:
                if self.reported_state(states[entity], self.max_report_age) == "unknown":
                    state = "stale_" + state
            if tile["kind"] in {"pc", "wake"}:
                feedback_item = states.get(tile.get("feedback"), {})
                state = self.reported_state(feedback_item, self.max_report_age)
                if state == "unknown":
                    last = {"on": "on", "off": "off", "online": "on", "offline": "off"}.get(feedback_item.get("state"))
                    if last:
                        state = "stale_" + last
            if tile["kind"] in {"scene", "scenes", "button"}:
                state = "ready" if entity in states and state != "unavailable" else "unknown"
            actions = [{"id": name, "label": name.replace("_", " ").title(),
                        "enabled": self.available(tile, name, states, services)
                        and not (tile["kind"] in POWER and pending)}
                       for name in tile.get("actions", {})]
            brightness = None
            if tile.get("brightness") and self.available(tile, "on", states, services):
                item = states[entity]
                if self.supports_brightness(item):
                    raw = item["attributes"].get("brightness")
                    brightness = max(1, min(100, round(raw * 100 / 255))) if type(raw) is int else 1
                    actions.append({"id": "brightness", "enabled": True})
            for action in actions:
                name = action["id"]
                if tile["kind"] in {"pc", "wake"}:
                    required = "on" if name == "shutdown" else "off"
                    action["enabled"] = action["enabled"] and state == required
                if tile["kind"] == "outlet":
                    feedback = self.reported_state(states.get(tile.get("feedback"), {}), self.max_report_age)
                    action["enabled"] = action["enabled"] and state == ("on" if name == "off" else "off")
                    if name == "off":
                        action["enabled"] = action["enabled"] and feedback == "off"
                if tile["kind"] == "media" and name == "source" and action["enabled"]:
                    action["sources"] = states.get(entity, {}).get("attributes", {}).get("source_list", [])
            own_pending = any(row[1] == tile["id"] for row in pending)
            if own_pending:
                state = "pending"
                actions.append({"id": "reconcile", "label": "Review power state", "enabled": True})
            reason = ""
            if tile["kind"] in POWER:
                feedback = self.reported_state(states.get(tile.get("feedback"), {}), self.max_report_age)
                if pending:
                    reason = "Power pending"
                elif feedback == "unknown" and (tile["kind"] != "outlet" or state == "on"):
                    reason = "Status unverified"
                elif tile["kind"] == "outlet" and state == "on" and feedback == "on":
                    reason = "PC is online"
            item = states.get(entity, {})
            if private_helper(item) and entity.startswith("input_text."):
                state = "private" if item.get("state") not in (None, "unknown", "unavailable") else item.get("state", "unknown")
            attrs = item.get("attributes") or {}
            is_weather = entity.startswith("weather.")
            weather = None
            if is_weather:
                unit = attrs.get("temperature_unit")
                temperature = attrs.get("temperature")
                weather = {"temperature":temperature if finite_number(temperature) else None,
                           "unit":unit if isinstance(unit, str) and len(unit) <= 8 else "",
                           "forecast": state not in {"unknown", "unavailable"} and "weather.get_forecasts" in services}
            extra = capabilities(item, services) if tile["kind"] in {"entity", "light", "media"} else []
            if tile.get("brightness"):
                extra = [cap for cap in extra if cap["id"] != "cap_brightness"]
            # Services are never sent to the client. Each action is resolved again on the server.
            controls = [{k: v for k, v in cap.items() if k != "service"} for cap in extra]
            result.append({"id": tile["id"], "name": tile["name"], "group": tile["group"],
                           "kind": "weather" if is_weather else tile["kind"], "state": state,
                           "weather": weather, "actions": actions, "reason": reason,
                           "controls": controls, "unit": attrs.get("unit_of_measurement", ""),
                           "device_class": attrs.get("device_class", ""),
                           "control_reason": "No supported actions for this entity."
                           if tile["kind"] == "entity" and not is_weather and not controls and state not in {"unknown", "unavailable"} else "",
                           "revision": self.revision, "status_role": tile.get("status_role"),
                           "muted": states.get(entity, {}).get("attributes", {}).get("is_volume_muted")
                           if tile["kind"] == "media" else None,
                           "brightness": brightness, "brightnessConfigured": bool(tile.get("brightness"))})
        return {"demo": False, "tiles": result, "connected": bool(states), "camera": bool(self.camera_entity),
                "read_only": os.environ.get("PANEL_CONTROL_READ_ONLY") == "1"}

    def challenge(self, payload):
        if not isinstance(payload, dict):
            return "400 Bad Request", {"error": "Invalid request."}
        if self.revision is not None and payload.get("revision") != self.revision:
            return "409 Conflict", {"error": "Dashboard changed. Wait for the refresh and try again."}
        tile = next((t for t in self.tiles if t["id"] == payload.get("id")), None)
        action = payload.get("action")
        secure_cap = tile and tile["kind"] == "entity" and isinstance(action, str) and action in SECURE_ACTIONS
        reconcile = tile and tile["kind"] in POWER and action == "reconcile" and any(
            row[1] == tile["id"] for row in self.ledger.pending())
        if not tile or not isinstance(action, str) or (not secure_cap and (
                not reconcile and (tile["kind"] not in CONFIRM or action not in tile.get("actions", {})))):
            return "400 Bad Request", {"error": "Invalid power action."}
        evidence = None
        if reconcile:
            try:
                row = next(row for row in self.ledger.pending() if row[1] == tile["id"])
                evidence = self.power_evidence(tile, row)
            except (OSError, URLError, ValueError, KeyError, TypeError, AttributeError, StopIteration, OverflowError, sqlite3.Error):
                return "409 Conflict", {"error": "Fresh independent evidence is required. Power remains blocked."}
        with self.lock:
            now = time.monotonic()
            self.challenges = {key: value for key, value in self.challenges.items() if value[2] > now}
            token = secrets.token_urlsafe(24)
            if len(self.challenges) >= 256:
                return "429 Too Many Requests", {"error": "Too many confirmations."}
            self.challenges[token] = ((tile["id"], action, now + 10, evidence) if reconcile
                                      else (tile["id"], action, now + 10))
        return "200 OK", {"confirmation": token, "evidence": evidence}

    def action(self, payload):
        deadline = time.monotonic() + 10
        if not isinstance(payload, dict):
            return "400 Bad Request", {"error": "Invalid request."}
        if self.revision is not None and payload.get("revision") != self.revision:
            return "409 Conflict", {"error": "Dashboard changed. Wait for the refresh and try again."}
        tile = next((t for t in self.tiles if t["id"] == payload.get("id")), None)
        name = payload.get("action")
        if tile and tile["kind"] in POWER and name == "reconcile":
            return self.review_power(tile, payload, deadline)
        if tile and isinstance(name, str) and name.startswith("cap_"):
            return self.capability_action(tile, name, payload, deadline)
        brightness = payload.get("brightness")
        is_brightness = name == "brightness" and tile and tile.get("brightness")
        if not tile or not isinstance(name, str) or (not is_brightness and name not in tile.get("actions", {})):
            return "404 Not Found", {"error": "Unknown action."}
        if is_brightness and (type(brightness) is not int or not 1 <= brightness <= 100):
            return "400 Bad Request", {"error": "Brightness must be between 1 and 100."}
        request_id = payload.get("request_id")
        if not isinstance(request_id, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{16,80}", request_id):
            return "400 Bad Request", {"error": "Invalid request ID."}
        binding_name = "on" if is_brightness else name
        binding = tile["actions"][binding_name]
        with self.lock:
            if tile["kind"] in CONFIRM:
                token = payload.get("confirmation")
                confirmation = self.challenges.pop(token, None) if isinstance(token, str) else None
                if not confirmation or confirmation[:2] != (tile["id"], name) or confirmation[2] <= time.monotonic():
                    return "409 Conflict", {"error": "Confirmation expired. Try again."}
            try:
                services = self.services(fresh=True)
                item = self.read(binding["entity"])
                if not self.available(tile, binding_name, {binding["entity"]: item}, services):
                    return "409 Conflict", {"error": "Action unavailable."}
                if is_brightness and not self.supports_brightness(item):
                    return "409 Conflict", {"error": "Brightness unavailable."}
                if tile["kind"] in {"light", "switch", "automation"}:
                    if item["state"] != payload.get("state") or item["state"] == name:
                        return "409 Conflict", {"error": "State changed. Refresh the panel."}
                if name == "source":
                    if payload.get("source") not in item["attributes"].get("source_list", []):
                        return "409 Conflict", {"error": "Source unavailable."}
                feedback = tile.get("feedback")
                expected = None
                if tile["kind"] in POWER:
                    self.reconcile()
                    if self.ledger.pending():
                        return "409 Conflict", {"error": "A power action is still pending."}
                    current = self.feedback_state(feedback)
                    if tile["kind"] == "outlet":
                        if name == "off":
                            if current != "off" or item["state"] != "on":
                                return "409 Conflict", {"error": "Computer is online or unverified."}
                            time.sleep(2)
                            if self.read(binding["entity"])["state"] != "on" or self.feedback_state(feedback) != "off":
                                return "409 Conflict", {"error": "Power safety check failed."}
                        elif item["state"] != "off":
                            return "409 Conflict", {"error": "Outlet is already on."}
                        # Outlet completion is verified from the outlet, never PC status.
                        feedback = binding["entity"]
                        expected = "off" if name == "off" else "on"
                    else:
                        required = "on" if name == "shutdown" else "off"
                        if current != required:
                            return "409 Conflict", {"error": "Computer state is unverified or changed."}
                        expected = "off" if name == "shutdown" else "on"
                if time.monotonic() >= deadline or (
                    tile["kind"] in CONFIRM and time.monotonic() >= confirmation[2]
                ):
                    return "409 Conflict", {"error": "Safety check expired. No command sent."}
                if not self.ledger.reserve(request_id, tile, feedback, expected):
                    return "409 Conflict", {"error": "Duplicate request blocked."}
                if time.monotonic() >= deadline or (
                    tile["kind"] in CONFIRM and time.monotonic() >= confirmation[2]
                ):
                    self.ledger.finish(request_id, "cancelled")
                    return "409 Conflict", {"error": "Safety check expired. No command sent."}
            except (OSError, URLError, ValueError, sqlite3.Error):
                return "503 Service Unavailable", {"error": "Safety check unavailable. No command sent."}
            try:
                domain, service = binding["service"].split(".")
                data = {"entity_id": binding["entity"]}
                if name == "source":
                    data["source"] = payload["source"]
                if name == "mute":
                    data["is_volume_muted"] = not item["attributes"]["is_volume_muted"]
                if is_brightness:
                    data["brightness_pct"] = brightness
                self.source.request("/api/services/" + domain + "/" + service, data)
            except (OSError, URLError, ValueError):
                return "502 Bad Gateway", {"error": "Outcome uncertain. Check Home Assistant before retrying."}
        return "200 OK", {"accepted": True}

    def power_evidence(self, tile, row):
        created = row[5]
        items = [self.feedback_item(tile["feedback"])]
        if tile["kind"] == "outlet":
            items.append(self.read(target_of(tile)))
        result = []
        for item in items:
            stamp = datetime.fromisoformat(item["last_reported"].replace("Z", "+00:00")).timestamp()
            state = self.reported_state(item, self.max_report_age)
            if stamp <= created or state == "unknown":
                raise ValueError("Unverified evidence")
            result.append(state)
        return result

    def review_power(self, tile, payload, deadline):
        """Release only on an explicit confirmation and fresh independent evidence."""
        with self.lock:
            token = payload.get("confirmation")
            confirmation = self.challenges.pop(token, None) if isinstance(token, str) else None
            if not confirmation or confirmation[:2] != (tile["id"], "reconcile") or confirmation[2] <= time.monotonic():
                return "409 Conflict", {"error": "Confirmation expired. Try again."}
            rows = [row for row in self.ledger.pending() if row[1] == tile["id"]]
            if len(rows) != 1:
                return "409 Conflict", {"error": "No single pending action to review."}
            request_id, _, _, _, _, created, _ = rows[0]
            try:
                evidence = self.power_evidence(tile, rows[0])
                if evidence != confirmation[3]:
                    raise ValueError("Evidence changed")
                if time.monotonic() >= min(deadline, confirmation[2]):
                    raise ValueError("Expired")
                self.ledger.finish(request_id, "reviewed")
            except (OSError, URLError, ValueError, KeyError, TypeError, AttributeError, OverflowError, sqlite3.Error):
                return "409 Conflict", {"error": "Fresh independent evidence is required. Power remains blocked."}
        return "200 OK", {"reviewed": True}

    def capability_action(self, tile, name, payload, deadline):
        if tile["kind"] not in {"entity", "light", "media"}:
            return "409 Conflict", {"error": "Control unavailable."}
        request_id = payload.get("request_id")
        if not isinstance(request_id, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{16,80}", request_id):
            return "400 Bad Request", {"error": "Invalid request ID."}
        entity = target_of(tile)
        if not ENTITY_ID.fullmatch(entity):
            return "409 Conflict", {"error": "Control unavailable."}
        with self.lock:
            if name in SECURE_ACTIONS:
                token = payload.get("confirmation")
                confirmation = self.challenges.pop(token, None) if isinstance(token, str) else None
                if not confirmation or confirmation[:2] != (tile["id"], name) or confirmation[2] <= time.monotonic():
                    return "409 Conflict", {"error": "Confirmation expired. Try again."}
            try:
                item = self.read(entity)
                cap = next((c for c in capabilities(item, self.services(fresh=True)) if c["id"] == name), None)
                if not cap or not cap.get("enabled", True):
                    return "409 Conflict", {"error": "Control unavailable."}
                data = dict(action_data(cap, payload.get("value")), entity_id=entity)
                if time.monotonic() >= deadline or (name in SECURE_ACTIONS and time.monotonic() >= confirmation[2]):
                    return "409 Conflict", {"error": "Safety check expired. No command sent."}
                if not self.ledger.reserve(request_id, {"id": tile["id"], "kind": "entity"}, None, None):
                    return "409 Conflict", {"error": "Duplicate request blocked."}
            except ValueError:
                return "400 Bad Request", {"error": "Invalid control value. No command sent."}
            except (OSError, URLError, sqlite3.Error):
                return "503 Service Unavailable", {"error": "Safety check unavailable. No command sent."}
            try:
                domain, service = cap["service"].split(".")
                self.source.request("/api/services/" + domain + "/" + service, data)
            except (OSError, URLError, ValueError):
                return "502 Bad Gateway", {"error": "Outcome uncertain. Check Home Assistant before retrying."}
        return "200 OK", {"accepted": True}


def secret(name):
    filename = os.environ.get(name + "_FILE")
    return Path(filename).read_text(encoding="utf-8").strip() if filename else os.environ.get(name, "")


def create_app():
    password = secret("PANEL_PASSWORD")
    if len(password) < 16 or not password.isascii():
        raise ValueError("Set a separate ASCII panel password of at least 16 characters.")
    token = secret("PANEL_HA_TOKEN")
    if not token:
        raise ValueError("Set the Home Assistant token.")
    return LivePanel(HomeAssistant(os.environ["PANEL_HA_URL"], token),
                     load_tiles(os.environ["PANEL_TILES_FILE"]), password,
                     Ledger(os.environ["PANEL_LEDGER_FILE"]),
                     camera_entity=os.environ.get("PANEL_CAMERA_ENTITY", ""))
