"""Bounded, server-owned Home Assistant controls. No client-supplied services."""
import math
import re

ENTITY_ID = re.compile(r"[a-z][a-z0-9_]*\.[a-z0-9_]+")
RGB_MODES = {"hs", "rgb", "rgbw", "rgbww", "xy"}
SECURE_ACTIONS = {"cap_lock", "cap_unlock", "cap_open_lock", "cap_disarm",
                  "cap_arm_home", "cap_arm_away", "cap_arm_night",
                  "cap_arm_vacation", "cap_arm_custom", "cap_alarm_trigger",
                  "cap_open", "cap_close", "cap_position"}


def private_helper(item):
    """Only an explicit HA text mode permits exposing an input_text value."""
    if not isinstance(item, dict):
        return True
    entity = item.get("entity_id", "")
    return (isinstance(entity, str) and entity.startswith("input_text.")
            and (not isinstance(item.get("attributes"), dict)
                 or item["attributes"].get("mode") != "text"))


def clean_tile(tile):
    """Persist bindings and preferences only; discard legacy runtime values."""
    if not isinstance(tile, dict):
        raise ValueError("Invalid tile.")
    fields = ("id", "name", "group", "kind", "entity", "feedback", "brightness", "status_role")
    result = {key: tile[key] for key in fields if key in tile}
    actions = tile.get("actions", {})
    if not isinstance(actions, dict) or not all(isinstance(v, dict) for v in actions.values()):
        raise ValueError("Invalid actions.")
    result["actions"] = {name: {k: v[k] for k in ("entity", "service") if k in v}
                         for name, v in actions.items()}
    return result


def finite_number(value):
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def target_of(tile):
    return tile.get("entity") or next((b["entity"] for b in tile.get("actions", {}).values()), "")


def capabilities(item, services):
    """Return controls supported by both current entity metadata and HA services."""
    if not isinstance(item, dict):
        return []
    entity = item.get("entity_id", "")
    if not isinstance(entity, str) or not ENTITY_ID.fullmatch(entity):
        return []
    domain = entity.split(".")[0]
    available = item.get("state") not in (None, "unknown", "unavailable")
    if not available and domain != "light":
        return []
    attrs = item.get("attributes") or {}
    if not isinstance(attrs, dict):
        return []
    flags = attrs.get("supported_features", 0)
    flags = flags if type(flags) is int else 0
    result = []

    def add(key, label, service, kind="button", **params):
        full = domain + "." + service
        if full in services:
            result.append(dict(id="cap_" + key, label=label, service=full, type=kind,
                               confirm=("cap_" + key in SECURE_ACTIONS), **params))

    def feature(bit):
        return bool(flags & bit)

    def number(key, label, service, field, low, high, step=1, value=None):
        values = (low, high, step)
        if all(finite_number(v) for v in values) and low <= high and step > 0:
            add(key, label, service, "number", field=field, min=low, max=high,
                step=step, value=value if finite_number(value) else None)

    def select(key, label, service, field, options, value=None):
        if isinstance(options, list) and 0 < len(options) <= 200 and all(
                isinstance(v, str) and 0 < len(v) <= 256 for v in options):
            add(key, label, service, "select", field=field, options=options, value=value)

    if domain == "light":
        modes = attrs.get("supported_color_modes") or []
        if available and isinstance(modes, list) and any(
                m in modes for m in ("brightness", "color_temp", "hs", "rgb", "rgbw", "rgbww", "white", "xy")):
            raw = attrs.get("brightness")
            number("brightness", "Brightness", "turn_on", "brightness_pct", 1, 100, 1,
                   round(raw * 100 / 255) if type(raw) is int else None)
        if available and isinstance(modes, list) and "color_temp" in modes:
            low, high = attrs.get("min_color_temp_kelvin"), attrs.get("max_color_temp_kelvin")
            if low is not None and high is not None:
                number("color_temp", "Color temperature (K)", "turn_on", "color_temp_kelvin",
                       low, high, 1, attrs.get("color_temp_kelvin"))
            else:
                number("color_temp", "Color temperature (mired)", "turn_on", "color_temp",
                       attrs.get("min_mireds"), attrs.get("max_mireds"), 1, attrs.get("color_temp"))
        if isinstance(modes, list) and any(m in modes for m in RGB_MODES):
            rgb, mode = attrs.get("rgb_color"), attrs.get("color_mode")
            reported = (item["state"] == "on" and isinstance(mode, str) and mode in RGB_MODES
                        and isinstance(rgb, (list, tuple)) and len(rgb) == 3
                        and all(type(channel) is int and 0 <= channel <= 255 for channel in rgb))
            value = "#%02x%02x%02x" % tuple(rgb) if reported else None
            add("rgb", "Color", "turn_on", "color", field="rgb_color", value=value,
                enabled=item["state"] == "on")
    elif domain == "fan":
        if feature(32): add("on", "On", "turn_on")
        if feature(16): add("off", "Off", "turn_off")
        if feature(1):
            number("speed", "Speed", "set_percentage", "percentage", 0, 100,
                   attrs.get("percentage_step") or 1, attrs.get("percentage"))
        if feature(2) and type(attrs.get("oscillating")) is bool:
            add("oscillate", "Oscillate", "oscillate", "boolean", field="oscillating",
                value=attrs["oscillating"])
        if feature(4):
            select("direction", "Direction", "set_direction", "direction", ["forward", "reverse"], attrs.get("direction"))
        if feature(8):
            select("preset", "Preset", "set_preset_mode", "preset_mode", attrs.get("preset_modes"), attrs.get("preset_mode"))
    elif domain == "cover":
        for bit, key, label, service in [(1,"open","Open","open_cover"), (2,"close","Close","close_cover"),
                (8,"stop","Stop","stop_cover"), (16,"open_tilt","Open tilt","open_cover_tilt"),
                (32,"close_tilt","Close tilt","close_cover_tilt"), (64,"stop_tilt","Stop tilt","stop_cover_tilt")]:
            if feature(bit): add(key, label, service)
        if feature(4):
            number("position", "Position", "set_cover_position", "position", 0, 100, 1, attrs.get("current_position"))
        if feature(128):
            number("tilt", "Tilt", "set_cover_tilt_position", "tilt_position", 0, 100, 1, attrs.get("current_tilt_position"))
    elif domain == "climate":
        select("mode", "Mode", "set_hvac_mode", "hvac_mode", attrs.get("hvac_modes"), item.get("state"))
        if feature(1):
            number("temperature", "Temperature", "set_temperature", "temperature",
                   attrs.get("min_temp"), attrs.get("max_temp"), attrs.get("target_temp_step") or 1,
                   attrs.get("temperature"))
        if feature(2):
            low, high, step = attrs.get("min_temp"), attrs.get("max_temp"), attrs.get("target_temp_step") or 1
            if all(finite_number(v) for v in (low, high, step)) and low <= high and step > 0:
                add("temperature_range", "Temperature range", "set_temperature", "range",
                    min=low, max=high, step=step, value=[attrs.get("target_temp_low"), attrs.get("target_temp_high")])
        if feature(4):
            number("humidity", "Humidity", "set_humidity", "humidity", 0, 100, 1, attrs.get("humidity"))
        for bit, key, label, service, field, options in [
                (8,"fan","Fan mode","set_fan_mode","fan_mode","fan_modes"),
                (16,"preset","Preset","set_preset_mode","preset_mode","preset_modes"),
                (32,"swing","Swing","set_swing_mode","swing_mode","swing_modes"),
                (512,"swing_horizontal","Horizontal swing","set_swing_horizontal_mode","swing_horizontal_mode","swing_horizontal_modes")]:
            if feature(bit): select(key, label, service, field, attrs.get(options), attrs.get(field))
        if feature(128): add("off", "Off", "turn_off")
        if feature(256): add("on", "On", "turn_on")
    elif domain == "humidifier":
        add("on", "On", "turn_on")
        add("off", "Off", "turn_off")
        number("humidity", "Humidity", "set_humidity", "humidity",
               attrs.get("min_humidity", 0), attrs.get("max_humidity", 100),
               attrs.get("target_humidity_step") or 1, attrs.get("humidity"))
        if feature(1):
            select("mode", "Mode", "set_mode", "mode", attrs.get("available_modes"), attrs.get("mode"))
    elif domain == "vacuum":
        for bit, key, label, service in [(1,"on","On","turn_on"),(2,"off","Off","turn_off"),
                (4,"pause","Pause","pause"),(8,"stop","Stop","stop"),(16,"return","Return home","return_to_base"),
                (512,"locate","Locate","locate"),(1024,"spot","Clean spot","clean_spot"),(8192,"start","Start","start")]:
            if feature(bit): add(key, label, service)
        if feature(32):
            select("speed", "Fan speed", "set_fan_speed", "fan_speed", attrs.get("fan_speed_list"), attrs.get("fan_speed"))
    elif domain == "media_player" and feature(4) and item.get("state") in {"on", "idle", "playing", "paused", "buffering"}:
        number("volume", "Volume", "volume_set", "volume_level", 0, 1, .01, attrs.get("volume_level"))
    elif domain == "lock":
        code = attrs.get("code_format")
        if code in (None, "", "number", "text"):
            params = {"requires_code": code} if code else {}
            add("lock", "Lock", "lock", **params)
            add("unlock", "Unlock", "unlock", **params)
            if feature(1): add("open_lock", "Open", "open", **params)
    elif domain == "alarm_control_panel":
        code = attrs.get("code_format")
        if code in (None, "", "number", "text"):
            required = {"requires_code": code} if code else {}
            arm = required if attrs.get("code_arm_required", True) else {}
            add("disarm", "Disarm", "alarm_disarm", **required)
            for bit, key, label, service in [(1,"arm_home","Arm home","alarm_arm_home"),
                    (2,"arm_away","Arm away","alarm_arm_away"),(4,"arm_night","Arm night","alarm_arm_night"),
                    (8,"alarm_trigger","Trigger","alarm_trigger"),(16,"arm_custom","Arm custom","alarm_arm_custom_bypass"),
                    (32,"arm_vacation","Arm vacation","alarm_arm_vacation")]:
                if feature(bit): add(key, label, service, **arm)
    elif domain == "timer":
        for key, label, service in [("start","Start","start"),("pause","Pause","pause"),
                                     ("cancel","Cancel","cancel"),("finish","Finish","finish")]:
            add(key, label, service)
    elif domain == "input_boolean":
        add("on", "On", "turn_on")
        add("off", "Off", "turn_off")
    elif domain == "input_number":
        number("value", "Value", "set_value", "value", attrs.get("min"), attrs.get("max"),
               attrs.get("step"), float(item["state"]) if re.fullmatch(r"-?\d+(\.\d+)?", str(item["state"])) else None)
    elif domain == "input_select":
        select("option", "Option", "select_option", "option", attrs.get("options"), item.get("state"))
    elif domain == "input_text":
        low, high = attrs.get("min", 0), attrs.get("max", 100)
        if not private_helper(item) and type(low) is int and type(high) is int and 0 <= low <= min(high, 255):
            add("text", "Text", "set_value", "text", field="value", min=low,
                max=min(high, 255), value=item.get("state"))
    elif domain == "input_datetime":
        has_date, has_time = attrs.get("has_date"), attrs.get("has_time")
        if type(has_date) is bool and type(has_time) is bool and (has_date or has_time):
            fmt = "datetime" if has_date and has_time else "date" if has_date else "time"
            add("datetime", "Date / time", "set_datetime", fmt, field=fmt, value=item.get("state"))
    return result


def action_data(cap, value):
    """Validate user input against freshly read capability metadata."""
    kind = cap["type"]
    if kind == "button":
        if cap.get("requires_code"):
            if not isinstance(value, str) or not 1 <= len(value) <= 64:
                raise ValueError("A code is required.")
            if cap["requires_code"] == "number" and not re.fullmatch(r"[0-9]+", value):
                raise ValueError("A numeric code is required.")
            return {"code": value}
        return {}
    if kind == "range":
        if not isinstance(value, list) or len(value) != 2:
            raise ValueError("Invalid range.")
        bounds = []
        for v in value:
            action_data(dict(cap, type="number", field="value"), v)
            bounds.append(v)
        if bounds[0] > bounds[1]: raise ValueError("Invalid range order.")
        return {"target_temp_low": bounds[0], "target_temp_high": bounds[1]}
    field = cap["field"]
    if kind == "number":
        if not finite_number(value) or not cap["min"] <= value <= cap["max"]:
            raise ValueError("Invalid number.")
        steps = (value - cap["min"]) / cap["step"]
        if abs(steps - round(steps)) > 0.00001:
            raise ValueError("Invalid step.")
    elif kind == "select":
        if value not in cap["options"]: raise ValueError("Invalid option.")
    elif kind == "boolean":
        if type(value) is not bool: raise ValueError("Invalid boolean.")
    elif kind == "color":
        if not isinstance(value, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
            raise ValueError("Invalid color.")
        value = [int(value[i:i+2], 16) for i in (1, 3, 5)]
    elif kind == "text":
        if not isinstance(value, str) or not cap["min"] <= len(value) <= cap["max"]:
            raise ValueError("Invalid text length.")
    elif kind in ("date", "time", "datetime"):
        patterns = {"date": r"\d{4}-\d{2}-\d{2}", "time": r"\d{2}:\d{2}(:\d{2})?",
                    "datetime": r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}(:\d{2})?"}
        if not isinstance(value, str) or not re.fullmatch(patterns[kind], value):
            raise ValueError("Invalid date or time.")
        from datetime import date, datetime, time
        {"date": date.fromisoformat, "time": time.fromisoformat, "datetime": datetime.fromisoformat}[kind](value)
    else:
        raise ValueError("Unsupported control.")
    return {field: value}
