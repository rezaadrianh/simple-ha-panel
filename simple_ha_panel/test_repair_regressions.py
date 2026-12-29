"""Regression tests for privacy, discovery and power review. All HA calls are fake."""
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from capabilities import capabilities, clean_tile, private_helper
from ha_discovery import inspect_view, tile_for
from live_panel import Ledger, LivePanel
from test_live_panel import FakeHA, TILES
from wizard_app import WizardApp

SECRET = "SYNTHETIC-PRIVATE-HELPER-7f21"


class RepairTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)
        self.ha = FakeHA()
        self.ha.states["input_text.secret"] = {
            "entity_id": "input_text.secret", "state": SECRET,
            "attributes": {"mode": "password", "min": 0, "max": 100}}
        self.ha.services["input_text"] = {"set_value": {}}
        self.tile = tile_for(self.ha.states["input_text.secret"], {"input_text.set_value"})
        self.panel = LivePanel(self.ha, [self.tile], "test-password-123456", Ledger(self.path / "ledger.db"))

    def test_private_helper_redacted_everywhere_and_rechecked(self):
        entity = self.ha.states["input_text.secret"]
        for mode in ("password", "future", None):
            with self.subTest(mode=mode):
                entity["attributes"]["mode"] = mode
                self.assertTrue(private_helper(entity))
                state = self.panel.state()
                self.assertNotIn(SECRET, json.dumps(state))
                self.assertEqual(state["tiles"][0]["state"], "private")
                self.assertEqual(state["tiles"][0]["controls"], [])
                status, _ = self.panel.action({"id": self.tile["id"], "action": "cap_text",
                    "request_id": "a" * 16, "value": "replacement"})
                self.assertEqual(status, "409 Conflict")
                self.assertEqual(self.ha.posts, [])
        entity["attributes"]["mode"] = "text"
        self.assertEqual(capabilities(entity, {"input_text.set_value"})[0]["id"], "cap_text")
        entity["state"] = "public"
        self.assertEqual(self.panel.state()["tiles"][0]["controls"][0]["value"], "public")
        entity["attributes"]["mode"] = "password"
        self.assertEqual(self.panel.action({"id": self.tile["id"], "action": "cap_text",
            "request_id": "b" * 16, "value": "new"})[0], "409 Conflict")
        self.assertEqual(self.ha.posts, [])
        entity["attributes"]["mode"] = "text"
        self.assertEqual(self.panel.action({"id": self.tile["id"], "action": "cap_text",
            "request_id": "c" * 16, "value": "new"})[0], "200 OK")
        self.assertEqual(self.ha.posts, [("/api/services/input_text/set_value",
            {"entity_id": "input_text.secret", "value": "new"})])

    def test_wizard_and_legacy_config_do_not_copy_runtime_values(self):
        dirty = dict(self.tile, state=SECRET, value=SECRET,
                     controls=[{"value": SECRET}], metadata={"value": SECRET})
        dirty["actions"] = {"run": {"entity": "button.test", "service": "button.press", "value": SECRET}}
        self.assertNotIn(SECRET, json.dumps(clean_tile(dirty)))
        (self.path / "config.json").write_text(json.dumps({"tiles": [dirty]}), encoding="utf-8")
        app = WizardApp(SimpleNamespace(directory=self.path, config=self.path / "config.json"))
        def reply(status, data):
            return status, data
        with patch.object(app, "source", return_value=self.ha):
            status, catalog = app.api("catalog", {}, {}, False, reply, None)
        self.assertEqual(status, "200 OK")
        self.assertNotIn(SECRET, json.dumps(catalog))
        self.assertTrue(next(i for i in catalog["items"] if i["entity"] == "input_text.secret")["private"])
        _, status_data = app.api("status", {}, {}, False, reply, None)
        self.assertNotIn(SECRET, json.dumps(status_data))
        self.assertEqual(self.ha.posts, [])

    def test_discovery_collisions_partial_actions_and_custom_warnings(self):
        a = tile_for({"entity_id": "a_b.c", "attributes": {}}, set())
        b = tile_for({"entity_id": "a.b_c", "attributes": {}}, set())
        self.assertNotEqual(a["id"], b["id"])
        light = tile_for({"entity_id": "light.a", "attributes": {"supported_color_modes": ["rgb"]}},
                         {"light.turn_off"})
        self.assertEqual(set(light["actions"]), {"off"})
        self.assertNotIn("brightness", light)
        entities, warnings = inspect_view({"sections": [{"cards": [
            {"entity": "light.a", "double_tap_action": {"action": "perform-action",
              "perform_action": "script.custom", "target": {"entity_id": "script.custom"},
              "data": {"extra": "value"}}}, {"type": "custom:example"}]}]})
        self.assertIn("light.a", entities)
        self.assertIn("script.custom", entities)
        self.assertEqual(len(warnings), 2)

    def test_wizard_warns_when_only_on_can_be_mapped(self):
        entity = "light.partial"
        self.ha.states[entity] = {"entity_id": entity, "state": "on", "attributes": {}}
        self.ha.services["light"] = {"turn_on": {}}
        card = {"entity": entity}
        for key, service in (("tap_action", "turn_off"), ("hold_action", "turn_on"),
                             ("double_tap_action", "toggle")):
            card[key] = {"action": "perform-action", "perform_action": "light." + service,
                         "target": {"entity_id": entity}}
        reader = lambda source: SimpleNamespace(read=lambda path: [{"cards": [card]}])
        app = WizardApp(SimpleNamespace(directory=self.path), reader=reader)
        with patch.object(app, "source", return_value=self.ha):
            status, data = app.api("views", {"path": "example"}, {}, False,
                                   lambda status, data: (status, data), None)
        self.assertEqual(status, "200 OK")
        view = data["views"][0]
        self.assertEqual(set(view["tiles"][0]["actions"]), {"on"})
        self.assertEqual(len(view["warnings"]), 2)
        self.assertTrue(any("light.turn_off" in warning for warning in view["warnings"]))
        self.assertTrue(any("light.toggle" in warning for warning in view["warnings"]))
        self.assertEqual(self.ha.posts, [])

    def test_reported_color_and_off_color_block(self):
        entity = "light.color"
        item = {"entity_id": entity, "state": "on", "attributes": {
            "supported_color_modes": ["xy", "color_temp"], "color_mode": "xy", "rgb_color": [10, 20, 30]}}
        self.ha.states[entity] = item
        self.ha.services["light"] = {"turn_on": {}}
        tile = tile_for(item, {"light.turn_on"})
        panel = LivePanel(self.ha, [tile], "test-password-123456", Ledger(self.path / "color.db"))
        def rgb():
            return next(c for c in panel.state()["tiles"][0]["controls"] if c["id"] == "cap_rgb")
        self.assertEqual(rgb()["value"], "#0a141e")
        for mode, color in (("color_temp", [10, 20, 30]), ("xy", [True, 20, 30]), ("xy", [10, 20, 256])):
            item["attributes"].update(color_mode=mode, rgb_color=color)
            self.assertIsNone(rgb()["value"])
        item["state"] = "off"
        self.assertFalse(rgb()["enabled"])
        payload = {"id": tile["id"], "action": "cap_rgb", "request_id": "c" * 16, "value": "#010203"}
        self.assertEqual(panel.action(payload)[0], "409 Conflict")
        self.assertEqual(self.ha.posts, [])
        item["state"] = "on"
        self.assertEqual(panel.action(payload)[0], "200 OK")
        self.assertEqual(panel.action(payload)[0], "409 Conflict")
        self.assertEqual(self.ha.posts, [("/api/services/light/turn_on",
                                         {"entity_id": entity, "rgb_color": [1, 2, 3]})])
        item["state"] = "unavailable"
        self.assertIsNone(rgb()["value"])
        self.assertFalse(rgb()["enabled"])

    def test_power_review_requires_new_evidence_and_one_use_confirmation(self):
        panel = LivePanel(self.ha, TILES, "test-password-123456", Ledger(self.path / "power.db"))
        created = datetime.now(timezone.utc)
        token = panel.challenge({"id": "pc", "action": "wake"})[1]["confirmation"]
        result = panel.action({"id": "pc", "action": "wake", "confirmation": token, "request_id": "d" * 16})
        self.assertEqual(result[0], "200 OK")
        self.assertEqual(len(self.ha.posts), 1)
        sensor = self.ha.states["binary_sensor.pc"]
        sensor["last_reported"] = (created - timedelta(seconds=2)).isoformat()
        self.assertEqual(panel.challenge({"id": "pc", "action": "reconcile"})[0], "409 Conflict")
        sensor["last_reported"] = (datetime.now(timezone.utc) + timedelta(milliseconds=1)).isoformat()
        # Use an actually elapsed timestamp for the fresh report.
        import time
        time.sleep(.02)
        status, challenge = panel.challenge({"id": "pc", "action": "reconcile"})
        self.assertEqual(status, "200 OK")
        self.assertEqual(challenge["evidence"], ["off"])
        sensor["state"] = "on"
        payload = {"id": "pc", "action": "reconcile", "confirmation": challenge["confirmation"]}
        self.assertEqual(panel.action(payload)[0], "409 Conflict")
        _, challenge = panel.challenge({"id": "pc", "action": "reconcile"})
        payload["confirmation"] = challenge["confirmation"]
        self.assertEqual(panel.action(payload)[0], "200 OK")
        self.assertEqual(panel.action(payload)[0], "409 Conflict")
        self.assertEqual(panel.ledger.pending(), [])
        self.assertEqual(len(self.ha.posts), 1)

    def test_readonly_http_denies_actions_without_posts(self):
        from test_server import call
        with patch.dict(os.environ, {"PANEL_CONTROL_READ_ONLY": "1"}):
            status, _ = call(self.panel, "/api/action",
                {"id": self.tile["id"], "action": "cap_text"}, key="test-password-123456")
        self.assertEqual(status, 403)
        self.assertEqual(self.ha.posts, [])

    def test_every_supported_capability_dispatches_exactly_once(self):
        cases = {
            "light": ({"supported_color_modes": ["rgb", "color_temp"], "min_color_temp_kelvin": 2000,
                       "max_color_temp_kelvin": 6500}, "turn_on"),
            "fan": ({"supported_features": 63, "oscillating": True, "preset_modes": ["auto"]},
                    "turn_on turn_off set_percentage oscillate set_direction set_preset_mode"),
            "cover": ({"supported_features": 255}, "open_cover close_cover stop_cover open_cover_tilt "
                      "close_cover_tilt stop_cover_tilt set_cover_position set_cover_tilt_position"),
            "climate": ({"supported_features": 511, "min_temp": 10, "max_temp": 30,
                         "hvac_modes": ["off", "heat"], "fan_modes": ["auto"], "preset_modes": ["eco"],
                         "swing_modes": ["off"], "target_temp_step": .5},
                        "set_hvac_mode set_temperature set_humidity set_fan_mode set_preset_mode "
                        "set_swing_mode turn_on turn_off"),
            "humidifier": ({"supported_features": 1, "available_modes": ["auto"]}, "turn_on turn_off set_humidity set_mode"),
            "vacuum": ({"supported_features": 16383, "fan_speed_list": ["low"]},
                       "turn_on turn_off pause stop return_to_base locate clean_spot start set_fan_speed"),
            "media_player": ({"supported_features": 4}, "volume_set"),
            "lock": ({"supported_features": 1, "code_format": "number"}, "lock unlock open"),
            "alarm_control_panel": ({"supported_features": 63, "code_format": "number"},
                       "alarm_disarm alarm_arm_home alarm_arm_away alarm_arm_night alarm_trigger "
                       "alarm_arm_custom_bypass alarm_arm_vacation"),
            "timer": ({}, "start pause cancel finish"),
            "input_boolean": ({}, "turn_on turn_off"),
            "input_number": ({"min": 0, "max": 10, "step": .5}, "set_value"),
            "input_select": ({"options": ["A", "B"]}, "select_option"),
            "input_text": ({"mode": "text", "min": 0, "max": 20}, "set_value"),
            "input_datetime": ({"has_date": True, "has_time": True}, "set_datetime"),
        }
        count = 0
        for domain, (attrs, services) in cases.items():
            entity = domain + ".fixture"
            self.ha.states[entity] = {"entity_id": entity, "state": "on", "attributes": attrs}
            self.ha.services[domain] = dict.fromkeys(services.split(), {})
            tile = {"id": "fixture", "name": "Fixture", "group": "Home", "kind": "entity",
                    "entity": entity, "actions": {}}
            self.panel.tiles = [tile]
            caps = capabilities(self.ha.states[entity], {domain + "." + s for s in services.split()})
            self.assertTrue(caps, domain)
            for cap in caps:
                with self.subTest(domain=domain, action=cap["id"]):
                    count += 1
                    kind = cap["type"]
                    value = {"number": cap.get("min"), "range": [cap.get("min"), cap.get("max")],
                             "select": (cap.get("options") or [None])[0], "boolean": True,
                             "color": "#123456", "text": "hello", "datetime": "2026-01-01 12:00:00"}.get(kind)
                    if cap.get("requires_code"):
                        value = "1234"
                    payload = {"id": "fixture", "action": cap["id"], "value": value,
                               "request_id": "request_%016d" % count}
                    if cap.get("confirm"):
                        status, challenge = self.panel.challenge(payload)
                        self.assertEqual(status, "200 OK")
                        payload["confirmation"] = challenge["confirmation"]
                    before = len(self.ha.posts)
                    self.assertEqual(self.panel.action(payload)[0], "200 OK")
                    self.assertEqual(len(self.ha.posts), before + 1)
                    self.assertEqual(self.panel.action(payload)[0] in ("200 OK",), False)
                    self.assertEqual(len(self.ha.posts), before + 1)


if __name__ == "__main__":
    unittest.main()
