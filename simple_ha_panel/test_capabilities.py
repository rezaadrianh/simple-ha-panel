import json
import tempfile
import unittest
from pathlib import Path

from capabilities import action_data, capabilities
from ha_discovery import tile_for, view_warnings
from live_panel import Ledger, LivePanel, load_tiles
from test_live_panel import FakeHA


def item(entity, state="on", **attrs):
    return {"entity_id": entity, "state": state, "attributes": attrs}


class CapabilityTests(unittest.TestCase):
    def test_families_and_missing_services(self):
        cases = [
            (item("light.a", supported_color_modes=["rgb", "color_temp"], min_color_temp_kelvin=2000,
                  max_color_temp_kelvin=6500), {"light.turn_on"}, {"cap_brightness", "cap_rgb", "cap_color_temp"}),
            (item("fan.a", supported_features=63, preset_modes=["auto"]), {"fan.turn_on", "fan.turn_off",
                  "fan.set_percentage", "fan.set_preset_mode"}, {"cap_on", "cap_off", "cap_speed", "cap_preset"}),
            (item("cover.a", supported_features=255), {"cover.open_cover", "cover.set_cover_position"},
                  {"cap_open", "cap_position"}),
            (item("climate.a", supported_features=3, min_temp=10, max_temp=30, target_temp_step=.5,
                  hvac_modes=["off", "heat"]), {"climate.set_temperature", "climate.set_hvac_mode"},
                  {"cap_temperature", "cap_temperature_range", "cap_mode"}),
            (item("humidifier.a", supported_features=1, available_modes=["auto"]), {"humidifier.set_mode"}, {"cap_mode"}),
            (item("vacuum.a", supported_features=8192 | 16), {"vacuum.start", "vacuum.return_to_base"}, {"cap_start", "cap_return"}),
            (item("media_player.a", supported_features=4), {"media_player.volume_set"}, {"cap_volume"}),
            (item("lock.a"), {"lock.lock", "lock.unlock"}, {"cap_lock", "cap_unlock"}),
            (item("alarm_control_panel.a", supported_features=3), {"alarm_control_panel.alarm_disarm",
                  "alarm_control_panel.alarm_arm_home"}, {"cap_disarm", "cap_arm_home"}),
            (item("timer.a"), {"timer.start", "timer.pause"}, {"cap_start", "cap_pause"}),
            (item("input_boolean.a"), {"input_boolean.turn_on"}, {"cap_on"}),
            (item("input_number.a", "3", min=0, max=10, step=1), {"input_number.set_value"}, {"cap_value"}),
            (item("input_select.a", "A", options=["A","B"]), {"input_select.select_option"}, {"cap_option"}),
            (item("input_text.a", "Hi", mode="text", min=0, max=20), {"input_text.set_value"}, {"cap_text"}),
            (item("input_datetime.a", "2026-01-01", has_date=True, has_time=False),
                  {"input_datetime.set_datetime"}, {"cap_datetime"}),
        ]
        for entity, services, expected in cases:
            with self.subTest(entity=entity["entity_id"]):
                self.assertEqual({c["id"] for c in capabilities(entity, services)}, expected)
                self.assertEqual(capabilities(entity, set()), [])
                unavailable = capabilities(dict(entity, state="unavailable"), services)
                self.assertTrue(all(control.get("enabled") is False for control in unavailable))
        secured = capabilities(item("lock.a", code_format="number"), {"lock.unlock"})[0]
        self.assertTrue(secured["confirm"])
        self.assertEqual(action_data(secured, "1234"), {"code":"1234"})
        with self.assertRaises(ValueError): action_data(secured, "abc")
        self.assertEqual(capabilities(item("input_text.a", mode="password"), {"input_text.set_value"}), [])

    def test_parameters_and_confirmations(self):
        caps = capabilities(item("climate.a", supported_features=2, min_temp=10, max_temp=30,
                                 target_temp_step=.5), {"climate.set_temperature"})
        cap = caps[0]
        self.assertEqual(action_data(cap, [18, 24.5]), {"target_temp_low":18, "target_temp_high":24.5})
        for bad in ([25, 20], [0, 20], [18.2, 20], [18], None):
            with self.assertRaises(ValueError): action_data(cap, bad)
        color = capabilities(item("light.a", supported_color_modes=["rgb"]), {"light.turn_on"})[-1]
        self.assertEqual(action_data(color, "#1234ab"), {"rgb_color":[18,52,171]})
        with self.assertRaises(ValueError): action_data(color, "red")
        self.assertTrue(capabilities(item("cover.a", supported_features=1), {"cover.open_cover"})[0]["confirm"])

    def test_readonly_and_custom_cards(self):
        self.assertEqual(tile_for(item("sensor.battery", "28", device_class="battery",
                                       unit_of_measurement="%"), set())["kind"], "sensor")
        self.assertEqual(tile_for(item("person.a", "home"), set())["kind"], "entity")
        self.assertTrue(view_warnings({"cards":[{"type":"custom:example"}]}))

    def test_validated_actions_use_one_post_and_no_bypass(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            ha = FakeHA()
            ha.states["cover.garage"] = item("cover.garage", "closed", supported_features=5)
            ha.states["input_number.a"] = item("input_number.a", "3", min=0, max=10, step=1)
            ha.services.update({"cover":{"open_cover":{}, "set_cover_position":{}},
                                "input_number":{"set_value":{}}})
            tiles = [tile_for(ha.states[k], set(), "Home") for k in ("cover.garage", "input_number.a")]
            mapping = path / "tiles.json"; mapping.write_text(json.dumps(tiles))
            self.assertEqual(load_tiles(mapping), tiles)
            panel = LivePanel(ha, tiles, "test", Ledger(path / "ledger.sqlite3"))
            garage, number = [t["id"] for t in tiles]
            def send(tile, action, request, **extra):
                return panel.action(dict(id=tile, action=action, request_id=request * 16, **extra))[0]
            self.assertEqual(send(garage, "cap_open", "a"), "409 Conflict")
            self.assertEqual(send(number, "cap_value", "b", value=11), "400 Bad Request")
            self.assertEqual(ha.posts, [])
            token = panel.challenge({"id":garage, "action":"cap_open"})[1]["confirmation"]
            self.assertEqual(send(garage, "cap_open", "a", confirmation=token), "200 OK")
            self.assertEqual(send(garage, "cap_open", "a", confirmation=token), "409 Conflict")
            self.assertEqual(send(number, "cap_value", "b", value=4), "200 OK")
            self.assertEqual(send(number, "cap_value", "b", value=4), "409 Conflict")
            self.assertEqual(ha.posts, [
                ("/api/services/cover/open_cover", {"entity_id":"cover.garage"}),
                ("/api/services/input_number/set_value", {"entity_id":"input_number.a", "value":4})])
            ha.services["input_number"] = {}
            self.assertEqual(send(number, "cap_value", "c", value=4), "409 Conflict")
            self.assertEqual(len(ha.posts), 2)


if __name__ == "__main__":
    unittest.main()
