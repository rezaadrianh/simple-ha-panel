"""Read-only Home Assistant dashboard discovery. Never calls a service."""
import json
import re
import hashlib
from contextlib import contextmanager
from urllib.parse import urlsplit, urlunsplit

from live_panel import ENTITY, MEDIA_ACTIONS, LivePanel


class DiscoveryError(ValueError):
    pass


def dashboard_socket(source):
    # Imported lazily so the existing REST-only workflows do not need a socket.
    import websocket
    origin = urlsplit(source.url)
    url = urlunsplit(("wss" if origin.scheme == "https" else "ws",
                      origin.netloc, "/api/websocket", "", ""))
    try:
        return websocket.create_connection(url, timeout=12, suppress_origin=True,
                                           http_no_proxy=["*"])
    except Exception as error:
        raise DiscoveryError("Cannot connect to the Home Assistant dashboard API.") from error


class DashboardReader:
    def __init__(self, source, connect=dashboard_socket):
        self.source, self.connect = source, connect

    @contextmanager
    def connection(self):
        ws = self.connect(self.source)
        def receive():
            try:
                raw = ws.recv()
            except Exception as error:
                raise DiscoveryError("Home Assistant dashboard connection failed.") from error
            if not isinstance(raw, str) or len(raw) > 8 * 1024 * 1024:
                raise DiscoveryError("Invalid dashboard response.")
            return json.loads(raw)
        def send(value):
            try:
                ws.send(json.dumps(value))
            except Exception as error:
                raise DiscoveryError("Home Assistant dashboard connection failed.") from error
        def command(number, kind, optional=False, **args):
            send(dict(args, id=number, type=kind))
            result = receive()
            if result.get("id") != number or not result.get("success"):
                if optional:
                    return None
                raise DiscoveryError("Dashboard unavailable or not permitted.")
            return result.get("result")
        try:
            if receive().get("type") != "auth_required":
                raise DiscoveryError("Unexpected Home Assistant handshake.")
            send({"type": "auth", "access_token": self.source.token})
            if receive().get("type") != "auth_ok":
                raise DiscoveryError("Home Assistant rejected dashboard access.")
            yield command
        finally:
            try:
                ws.close()
            except Exception:
                pass

    def read(self, path=None):
        with self.connection() as command:
            panels = command(1, "get_panels")
            if not isinstance(panels, dict):
                raise DiscoveryError("Invalid dashboard list.")
            allowed = {key: item for key, item in panels.items()
                       if isinstance(key, str) and re.fullmatch(r"[a-zA-Z0-9_-]+", key)
                       and isinstance(item, dict) and item.get("component_name") == "lovelace"}
            if path is None:
                return [{"path": key, "title": item.get("title") or key}
                        for key, item in allowed.items()]
            if path not in allowed:
                raise DiscoveryError("Dashboard is not available to this account.")
            args = {"force": False}
            if path != "lovelace":
                args["url_path"] = path
            config = command(2, "lovelace/config", **args)
            if not isinstance(config, dict) or not isinstance(config.get("views"), list):
                raise DiscoveryError("This dashboard has no readable views. Use All Devices instead.")
            return config["views"]

    def registry(self):
        with self.connection() as command:
            entities = command(1, "config/entity_registry/list", optional=True)
            devices = command(2, "config/device_registry/list", optional=True)
            areas = command(3, "config/area_registry/list", optional=True)
        if not isinstance(entities, list) or not isinstance(devices, list):
            return {}
        area_names = {a.get("area_id"): a.get("name", "") for a in (areas or []) if isinstance(a, dict)}
        device_names = {d.get("id"): {"name": d.get("name_by_user") or d.get("name") or "Device",
                        "area": area_names.get(d.get("area_id"), "")}
                        for d in devices if isinstance(d, dict) and d.get("id")}
        result = {}
        for entry in entities:
            if not isinstance(entry, dict) or not entry.get("entity_id"):
                continue
            device = device_names.get(entry.get("device_id"), {})
            result[entry["entity_id"]] = {"device": device.get("name", ""),
                "area": area_names.get(entry.get("area_id"), "") or device.get("area", "")}
        return result


def tile_for(item, services, group="Devices"):
    """Suggest only actions expressible by the existing validated tile model."""
    entity = item.get("entity_id", "")
    if not isinstance(entity, str) or not ENTITY.fullmatch(entity):
        return None
    domain = entity.split(".")[0]
    attrs = item.get("attributes") or {}
    if not isinstance(attrs, dict):
        return None
    name = str(attrs.get("friendly_name") or entity)[:64]
    group = str(group or "Devices")[:64]
    # Hash the canonical ID, including its dot, to distinguish a_b.c and a.b_c.
    raw_id = "auto_" + entity.replace(".", "_")
    tile = {"id": raw_id[:47] + "_" + hashlib.sha256(entity.encode()).hexdigest()[:16],
            "name": name, "group": group, "kind": domain, "actions": {}}
    def readonly_or_extended():
        return dict(tile, kind="entity", entity=entity, actions={})
    def bind(action, service):
        if service in services:
            tile["actions"][action] = {"entity": entity, "service": service}
    if domain in ("light", "switch", "automation"):
        bind("on", domain + ".turn_on")
        bind("off", domain + ".turn_off")
        if not tile["actions"]:
            return readonly_or_extended()
        if domain == "light" and "on" in tile["actions"] and LivePanel.supports_brightness(item):
            tile["brightness"] = True
    elif domain in ("binary_sensor", "sensor"):
        tile.update(kind="sensor", entity=entity)
    elif domain in ("scene", "script"):
        tile["kind"] = "scene"
        bind("run", domain + ".turn_on")
    elif domain in ("button", "input_button"):
        tile["kind"] = "button"
        bind("run", domain + ".press")
    elif domain == "media_player":
        tile["kind"] = "media"
        flags = attrs.get("supported_features", 0)
        if not isinstance(flags, int):
            return readonly_or_extended()
        for action, (service, bit) in MEDIA_ACTIONS.items():
            if flags & bit and (action != "source" or attrs.get("source_list")):
                if action != "mute" or type(attrs.get("is_volume_muted")) is bool:
                    bind(action, domain + "." + service)
    else:
        return readonly_or_extended()
    if tile["kind"] != "sensor" and not tile["actions"]:
        return readonly_or_extended()
    return tile


def inspect_view(view, representable=None):
    """Inventory entities and flag actions that cannot be represented faithfully."""
    found, warnings = [], set()
    children = ("entity", "entities", "badges", "cards", "sections", "card", "elements")
    action_keys = ("tap_action", "hold_action", "double_tap_action")
    simple = {"light": {"turn_on", "turn_off", "toggle"},
              "switch": {"turn_on", "turn_off", "toggle"},
              "automation": {"turn_on", "turn_off", "toggle"},
              "scene": {"turn_on"}, "script": {"turn_on"},
              "button": {"press"}, "input_button": {"press"}}
    def matches(entity_id, service):
        if not isinstance(entity_id, str) or not ENTITY.fullmatch(entity_id):
            return False
        domain, name = service.split(".", 1)
        return (entity_id.startswith(domain + ".")
                and (representable(entity_id, service) if representable is not None
                     else name in simple.get(domain, set())))

    def warn(entity_id=None, service=None):
        if isinstance(entity_id, str) and ENTITY.fullmatch(entity_id) and service:
            warnings.add(f"{entity_id}: {service} cannot be included in this panel. Use an HA Script, Scene or Button for custom actions.")
        else:
            warnings.add("Dashboard actions are not imported. Use an HA Script, Scene or Button for custom actions.")
    def entity(value, depth):
        if isinstance(value, str) and ENTITY.fullmatch(value):
            found.append(value)
        elif isinstance(value, list):
            for entry in value[:1000]:
                entity(entry, depth + 1) if depth < 16 else None
    def walk(node, depth=0):
        if depth > 16 or len(found) >= 1000:
            return
        if isinstance(node, str):
            entity(node, depth)
        elif isinstance(node, list):
            for entry in node[:1000]:
                walk(entry, depth + 1)
        elif isinstance(node, dict):
            if str(node.get("type", "")).startswith("custom:"):
                warnings.add("Custom cards are skipped. Choose their entities in All Devices.")
                return
            for key in children:
                if key in node:
                    walk(node[key], depth + 1)
            for key in action_keys:
                action = node.get(key)
                if not isinstance(action, dict):
                    continue
                kind = action.get("action")
                if kind in ("none", "more-info"):
                    continue
                if kind == "toggle":
                    target = node.get("entity")
                    service = target.split(".")[0] + ".toggle" if isinstance(target, str) else ""
                    if service and matches(target, service):
                        continue
                    warn(target, service)
                    continue
                parts = [action.get(k) for k in ("target", "data", "service_data") if action.get(k)]
                for part in parts:
                    if isinstance(part, dict) and "entity_id" in part:
                        entity(part["entity_id"], depth)
                target = parts[0] if len(parts) == 1 else {}
                entity_id = target.get("entity_id") if isinstance(target, dict) and set(target) == {"entity_id"} else None
                if isinstance(entity_id, str):
                    entity(entity_id, depth)
                    service = action.get("perform_action") or action.get("service")
                    if isinstance(service, str) and ENTITY.fullmatch(service):
                        primary = node.get("entity")
                        same_tile = not isinstance(primary, str) or primary == entity_id
                        if same_tile and kind in ("perform-action", "call-service") and matches(entity_id, service):
                            continue
                        warn(entity_id, service)
                        continue
                warn()
    walk(view)
    return list(dict.fromkeys(found)), sorted(warnings)


def view_entities(view):
    return inspect_view(view)[0]


def view_warnings(view):
    return inspect_view(view)[1]
