import json
import os
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.error import URLError

from live_panel import Ledger, LivePanel, load_tiles
from server import HomeAssistant, create_live_app
from test_server import call


def binding(entity, service):
    return {"entity": entity, "service": service}


TILES = [
    {"id": "pc", "name": "Gaming PC", "group": "Computers", "kind": "pc",
     "feedback": "binary_sensor.pc", "actions": {
         "wake": binding("button.wake", "button.press"),
         "shutdown": binding("script.shutdown", "script.turn_on")}},
    {"id": "outlet", "name": "PC Outlet", "group": "Computers", "kind": "outlet",
     "feedback": "binary_sensor.pc", "actions": {
         "on": binding("switch.outlet", "switch.turn_on"),
         "off": binding("switch.outlet", "switch.turn_off")}},
    {"id": "lamp", "name": "Desk Lamp", "group": "Room", "kind": "light",
     "actions": {"on": binding("light.desk", "light.turn_on"),
                 "off": binding("light.desk", "light.turn_off")}},
    {"id": "ac", "name": "AC", "group": "Room", "kind": "scenes",
     "actions": {"on": binding("scene.ac_on", "scene.turn_on"),
                 "off": binding("scene.ac_off", "scene.turn_on")}},
]


class FakeHA:
    def __init__(self):
        self.states = {}
        self.posts = []
        self.sensor_reads = []
        self.fail_post = False
        for tile in TILES:
            for action in tile["actions"].values():
                self.states[action["entity"]] = self.item(action["entity"], "on")
        self.states["binary_sensor.pc"] = self.item("binary_sensor.pc", "off")
        self.services = {}
        for tile in TILES:
            for action in tile["actions"].values():
                domain, service = action["service"].split(".")
                self.services.setdefault(domain, {})[service] = {}

    @staticmethod
    def item(entity, state):
        return {"entity_id": entity, "state": state, "attributes": {},
                "last_reported": datetime.now(timezone.utc).isoformat()}

    def request(self, path, data=None):
        if path == "/api/template":
            import re
            entity = re.search(r"states\['([^']+)'\]", data["template"]).group(1)
            if entity not in self.states:
                return {}
            return dict(self.request("/api/states/" + entity))
        if data is not None:
            self.posts.append((path, data))
            if self.fail_post:
                raise URLError("timeout")
            return []
        if path == "/api/services":
            return [{"domain": domain, "services": services} for domain, services in self.services.items()]
        if path == "/api/states":
            return list(self.states.values())
        entity = path.removeprefix("/api/states/")
        if entity == "binary_sensor.pc" and self.sensor_reads:
            self.states[entity]["state"] = self.sensor_reads.pop(0)
        return self.states[entity]

    reported_state = HomeAssistant.reported_state


class LiveTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "ledger.sqlite3"
        self.ha = FakeHA()
        self.panel = LivePanel(self.ha, TILES, "test-password-123456", Ledger(self.path))

    def action(self, tile, action, **extra):
        payload = {"id": tile, "action": action, "request_id": "a" * 16, **extra}
        return self.panel.action(payload)[0]

    def test_weather_current_and_cached_daily_forecast_use_configured_tile(self):
        self.panel.tiles = [dict(id="weather", name="Home", group="Room", kind="entity",
                                 entity="weather.home", actions={}), TILES[2]]
        self.ha.states["weather.home"] = dict(entity_id="weather.home", state="partlycloudy",
                                               attributes={"temperature":30.6,"temperature_unit":"°C"})
        self.ha.services["weather"] = {"get_forecasts": {}}
        weather = self.panel.state()["tiles"][0]
        self.assertEqual(weather["kind"], "weather")
        self.assertEqual(weather["weather"], {"temperature":30.6, "unit":"°C", "forecast":True})
        self.assertFalse(weather["control_reason"])
        self.assertEqual(self.ha.posts, [])
        with patch.object(self.ha, "request", return_value={
            "service_response":{"weather.home":{"forecast":[
                {"datetime":"2026-12-29T12:00:00+00:00","condition":"rainy","temperature":30,"templow":25},
                {"datetime":"bad","temperature":99}]}}}) as request:
            self.assertIsNone(self.panel.weather_forecast("lamp"))
            expected = [{"date":"2026-12-29","condition":"rainy","high":30,"low":25}]
            self.assertEqual(self.panel.weather_forecast("weather"), expected)
            self.assertEqual(self.panel.weather_forecast("weather"), expected)
        request.assert_called_once_with("/api/services/weather/get_forecasts?return_response",
                                        {"entity_id":"weather.home","type":"daily"})

    def test_brightness_uses_configured_target(self):
        self.panel.tiles = [{**TILES[2], "brightness": True}]
        self.ha.states["light.desk"]["attributes"]["supported_color_modes"] = ["hs"]
        self.ha.states["light.desk"]["state"] = "off"
        self.assertEqual(self.action("lamp", "brightness", state="off", brightness=101), "400 Bad Request")
        self.assertEqual(self.ha.posts, [])
        self.assertEqual(self.action("lamp", "brightness", state="off", brightness=25), "200 OK")
        self.assertEqual(self.ha.posts, [("/api/services/light/turn_on",
                                         {"entity_id": "light.desk", "brightness_pct": 25})])

    def test_camera_requires_panel_auth_and_uses_configured_entity(self):
        from unittest.mock import Mock
        self.panel.camera_entity = "camera.example"
        self.ha.camera_frame = Mock(return_value=("image/jpeg", b"\xff\xd8\xffframe"))
        response = []
        def start(status, headers):
            response.append((status, dict(headers)))
        environ = {"PATH_INFO":"/api/camera", "REQUEST_METHOD":"GET"}
        self.panel(environ, start)
        self.assertEqual(response[-1][0], "401 Unauthorized")
        self.ha.camera_frame.assert_not_called()
        from base64 import b64encode
        environ["HTTP_AUTHORIZATION"] = "Basic " + b64encode(b"panel:test-password-123456").decode()
        self.assertEqual(self.panel(environ, start), [b"\xff\xd8\xffframe"])
        self.assertEqual(response[-1][1]["Content-Type"], "image/jpeg")
        self.ha.camera_frame.assert_called_once_with("camera.example")

    def test_media_controls_follow_supported_features(self):
        tile = {"id": "tv", "name": "TV", "group": "Media", "kind": "media",
                "actions": {k: binding("media_player.tv", "media_player." + v)
                            for k, v in {"on":"turn_on", "off":"turn_off", "mute":"volume_mute",
                                         "pause":"media_pause", "stop":"media_stop"}.items()}}
        self.panel.tiles = [tile]
        item = self.ha.states["media_player.tv"] = self.ha.item("media_player.tv", "off")
        item["attributes"] = {"supported_features": 128 | 256 | 8 | 1, "is_volume_muted": False}
        self.ha.services["media_player"] = {a["service"].split(".")[1]: {} for a in tile["actions"].values()}
        self.assertEqual(self.action("tv", "mute"), "409 Conflict")
        item["state"] = "playing"
        self.assertEqual(self.action("tv", "stop"), "409 Conflict")
        self.assertEqual(self.ha.posts, [])
        self.assertEqual(self.action("tv", "mute"), "200 OK")

    def confirm(self, tile, action):
        status, result = self.panel.challenge({"id": tile, "action": action})
        self.assertEqual(status, "200 OK")
        return result["confirmation"]

    def test_outlet_off_available_online_but_requires_confirmation(self):
        self.ha.states["binary_sensor.pc"]["state"] = "on"
        outlet = next(tile for tile in self.panel.state()["tiles"] if tile["id"] == "outlet")
        self.assertEqual(outlet["reason"], "PC is online")
        self.assertTrue(next(a for a in outlet["actions"] if a["id"] == "off")["enabled"])
        self.assertEqual(self.action("outlet", "off"), "409 Conflict")
        self.assertEqual(self.ha.posts, [])
        token = self.confirm("outlet", "off")
        self.assertEqual(self.ha.posts, [])
        self.assertEqual(self.action("outlet", "off", confirmation=token), "200 OK")
        self.assertEqual(self.action("outlet", "off", confirmation=token), "409 Conflict")
        self.assertEqual(self.ha.posts, [("/api/services/switch/turn_off", {"entity_id": "switch.outlet"})])

    def test_pending_pc_command_does_not_block_confirmed_outlet_off(self):
        self.ha.states["binary_sensor.pc"]["last_reported"] = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        self.assertEqual(self.action("pc", "wake", confirmation=self.confirm("pc", "wake")), "409 Conflict")
        self.assertEqual(self.ha.posts, [])
        self.ha.states["binary_sensor.pc"]["last_reported"] = datetime.now(timezone.utc).isoformat()
        self.ha.fail_post = True
        self.assertEqual(self.action("pc", "wake", confirmation=self.confirm("pc", "wake")), "502 Bad Gateway")
        restarted = LivePanel(self.ha, TILES, "test-password-123456", Ledger(self.path))
        self.assertEqual(len(restarted.ledger.pending()), 1)
        self.ha.fail_post = False
        token = restarted.challenge({"id": "outlet", "action": "off"})[1]["confirmation"]
        self.assertEqual(restarted.action({"id": "outlet", "action": "off", "request_id": "b" * 16,
                                           "confirmation": token})[0], "200 OK")
        second = restarted.challenge({"id":"outlet", "action":"off"})[1]["confirmation"]
        self.assertEqual(restarted.action({"id":"outlet", "action":"off", "request_id":"c" * 16,
                                           "confirmation":second})[0], "409 Conflict")
        self.assertEqual(len(self.ha.posts), 2)

    def test_live_feedback_overrides_stale_rest_for_power_guards(self):
        sensor = "binary_sensor.pc"
        self.ha.states[sensor]["last_reported"] = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        live = self.ha.item(sensor, "on")
        original = self.ha.request

        def request(path, data=None):
            if path == "/api/template":
                return dict(live)
            return original(path, data)

        with patch.object(self.ha, "request", side_effect=request):
            tiles = {tile["id"]: tile for tile in self.panel.state()["tiles"]}
            self.assertEqual(tiles["pc"]["state"], "on")
            self.assertTrue(next(a for a in tiles["pc"]["actions"] if a["id"] == "shutdown")["enabled"])
            self.assertEqual(self.ha.posts, [])
            live["state"] = "off"
            self.assertEqual(self.action("pc", "wake", confirmation=self.confirm("pc", "wake")), "200 OK")
            self.assertEqual(self.action("outlet", "off", confirmation=self.confirm("outlet", "off"),
                                         request_id="b"*16), "200 OK")
            self.assertEqual(len(self.ha.posts), 2)

    def test_failed_pc_feedback_still_blocks_wake_but_not_outlet_off(self):
        for report in ({}, {"entity_id":"binary_sensor.pc", "state":"off", "last_reported":"invalid"},
                       self.ha.item("binary_sensor.pc", "unknown")):
            with patch.object(self.ha, "reported_state", return_value=report):
                self.assertEqual(self.action("pc", "wake", confirmation=self.confirm("pc", "wake")), "409 Conflict")
                outlet = next(tile for tile in self.panel.state()["tiles"] if tile["id"] == "outlet")
                self.assertTrue(next(a for a in outlet["actions"] if a["id"] == "off")["enabled"])
        with patch.object(self.ha, "reported_state", side_effect=URLError("offline")):
            self.assertEqual(self.action("pc", "wake", confirmation=self.confirm("pc", "wake")), "503 Service Unavailable")
        self.assertEqual(self.ha.posts, [])
        with patch.object(self.ha, "reported_state", side_effect=URLError("offline")):
            self.assertEqual(self.action("outlet", "off", confirmation=self.confirm("outlet", "off")), "200 OK")
        self.assertEqual(len(self.ha.posts), 1)

    def test_shutdown_and_other_actions_use_exact_targets(self):
        self.ha.states["binary_sensor.pc"]["state"] = "on"
        self.assertEqual(self.action("pc", "shutdown", confirmation=self.confirm("pc", "shutdown")), "200 OK")
        self.ha.states["binary_sensor.pc"]["state"] = "off"
        self.panel.state()
        self.assertEqual(self.action("lamp", "off", state="on", request_id="b" * 16), "200 OK")
        self.assertEqual(self.action("lamp", "off", state="on", request_id="b" * 16), "409 Conflict")
        self.assertEqual(self.action("ac", "off", request_id="c" * 16), "200 OK")
        self.assertEqual(self.ha.posts, [
            ("/api/services/script/turn_on", {"entity_id": "script.shutdown"}),
            ("/api/services/light/turn_off", {"entity_id": "light.desk"}),
            ("/api/services/scene/turn_on", {"entity_id": "scene.ac_off"})])

    def test_http_auth_and_configuration(self):
        self.assertEqual(call(self.panel, "/api/action", {})[0], 401)
        self.assertEqual(call(self.panel, "/api/action", {}, "test-password-123456", False)[0], 403)
        path = Path(self.temp.name) / "tiles.json"
        path.write_text(json.dumps(TILES), encoding="utf-8")
        self.assertEqual(load_tiles(path), TILES)
        invalid = json.loads(json.dumps(TILES))
        invalid[2]["actions"]["off"] = binding("switch.outlet", "switch.turn_off")
        path.write_text(json.dumps(invalid), encoding="utf-8")
        with self.assertRaises(ValueError):
            load_tiles(path)

    def test_power_wake_and_outlet_on(self):
        self.ha.states["switch.outlet"]["state"] = "off"
        token = self.confirm("outlet", "on")
        self.assertEqual(self.action("outlet", "on", confirmation=token), "200 OK")
        # Windows wall-clock resolution can otherwise equal the reservation time.
        import time
        time.sleep(.04)
        self.ha.states["switch.outlet"]["state"] = "on"
        self.ha.states["switch.outlet"]["last_reported"] = datetime.now(timezone.utc).isoformat()
        self.panel.state()
        token = self.confirm("pc", "wake")
        self.assertEqual(self.action("pc", "wake", confirmation=token, request_id="b" * 16), "200 OK")
        self.assertEqual(self.ha.posts, [
            ("/api/services/switch/turn_on", {"entity_id": "switch.outlet"}),
            ("/api/services/button/press", {"entity_id": "button.wake"})])

    def test_light_scene_and_media_actions(self):
        media = {"id": "tv", "name": "TV", "group": "Media", "kind": "media", "actions": {}}
        for name, service in {"on": "turn_on", "off": "turn_off", "play": "media_play",
                              "pause": "media_pause", "volume_up": "volume_up",
                              "volume_down": "volume_down", "source": "select_source"}.items():
            media["actions"][name] = binding("media_player.tv", "media_player." + service)
            self.ha.services.setdefault("media_player", {})[service] = {}
        self.ha.states["media_player.tv"] = self.ha.item("media_player.tv", "on")
        self.ha.states["media_player.tv"]["attributes"] = {
            "supported_features": 128 | 256 | 16384 | 1 | 1024 | 2048, "source_list": ["HDMI 1"]}
        self.panel.tiles = TILES + [media]
        for index, name in enumerate(media["actions"]):
            self.ha.states["media_player.tv"]["state"] = "off" if name == "on" else "on"
            payload = {"id": "tv", "action": name, "request_id": str(index) * 16, "source": "HDMI 1"}
            self.assertEqual(self.panel.action(payload)[0], "200 OK")
        self.assertEqual(len(self.ha.posts), 7)
        self.assertEqual(self.ha.posts[-1], ("/api/services/media_player/select_source",
                                              {"entity_id": "media_player.tv", "source": "HDMI 1"}))
        payload = {"id": "tv", "action": "source", "request_id": "z" * 16, "source": "Unknown"}
        self.assertEqual(self.panel.action(payload)[0], "409 Conflict")
        self.ha.states["media_player.tv"]["attributes"]["supported_features"] = 0
        self.assertEqual(self.panel.action({**payload, "source": "HDMI 1"})[0], "409 Conflict")
        self.assertEqual(len(self.ha.posts), 7)

    def test_expired_confirmation_still_blocks_with_missing_feedback(self):
        token = self.confirm("outlet", "off")
        tile, action, _ = self.panel.challenges[token]
        self.panel.challenges[token] = (tile, action, 0)
        self.assertEqual(self.action("outlet", "off", confirmation=token), "409 Conflict")
        self.assertEqual(self.ha.posts, [])
        del self.ha.states["binary_sensor.pc"]["last_reported"]
        token = self.confirm("outlet", "off")
        self.assertEqual(self.action("outlet", "off", confirmation=token), "200 OK")
        self.assertEqual(len(self.ha.posts), 1)

    def test_protected_outlet_cannot_be_reclassified_after_restart(self):
        disguised = [{"id": "other", "name": "Other", "group": "Room", "kind": "switch",
                      "actions": {"off": binding("switch.outlet", "switch.turn_off")}}]
        with self.assertRaises(ValueError):
            LivePanel(self.ha, disguised, "test-password-123456", Ledger(self.path))
        self.assertEqual(self.ha.posts, [])

    def test_confirmation_over_wsgi(self):
        password = "test-password-123456"
        status, raw = call(self.panel, "/api/confirm", {"id": "outlet", "action": "off"}, password)
        self.assertEqual(status, 200)
        token = json.loads(raw)["confirmation"]
        payload = {"id": "outlet", "action": "off", "confirmation": token, "request_id": "d" * 16}
        self.ha.states["binary_sensor.pc"]["state"] = "on"
        self.assertEqual(self.ha.posts, [])
        self.assertEqual(call(self.panel, "/api/action", payload, password)[0], 200)
        self.assertEqual(call(self.panel, "/api/action", payload, password)[0], 409)
        self.assertEqual(self.ha.posts, [("/api/services/switch/turn_off", {"entity_id": "switch.outlet"})])

    def test_live_factory_and_source_mapping(self):
        media = {"id": "tv", "name": "TV", "group": "Media", "kind": "media",
                 "actions": {"source": binding("media_player.tv", "media_player.select_source")}}
        mapping = Path(self.temp.name) / "tiles.json"
        mapping.write_text(json.dumps(TILES + [media]), encoding="utf-8")
        env = {"PANEL_HA_URL": "http://127.0.0.1:1", "PANEL_HA_TOKEN": "mock-token",
               "PANEL_PASSWORD": "test-password-123456", "PANEL_TILES_FILE": str(mapping),
               "PANEL_LEDGER_FILE": str(self.path)}
        with patch.dict(os.environ, env, clear=True):
            app = create_live_app()
        self.assertEqual(app.tiles[-1], media)

    def test_old_feedback_does_not_complete_pending(self):
        self.ha.states["binary_sensor.pc"]["state"] = "on"
        self.assertEqual(self.action("pc", "shutdown", confirmation=self.confirm("pc", "shutdown")), "200 OK")
        self.ha.states["binary_sensor.pc"]["state"] = "off"
        self.panel.state()
        self.assertEqual(len(self.panel.ledger.pending()), 1)
        self.ha.states["binary_sensor.pc"]["last_reported"] = datetime.now(timezone.utc).isoformat()
        self.panel.state()
        self.assertEqual(self.panel.ledger.pending(), [])

    def test_concurrent_power_reservations_share_ledger(self):
        barrier = threading.Barrier(2)
        results = []

        def reserve(request_id):
            ledger = Ledger(self.path)
            barrier.wait(timeout=5)
            results.append(ledger.reserve(request_id, TILES[0], "binary_sensor.pc", "on"))

        workers = [threading.Thread(target=reserve, args=(key,)) for key in ("a", "b")]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(timeout=10)
        self.assertCountEqual(results, [True, False])

    def test_expired_during_checks_sends_nothing(self):
        token = self.confirm("outlet", "off")
        clock = [100.0]
        self.panel.challenges[token] = ("outlet", "off", 105.0)

        def slow_check(*args, **kwargs):
            clock[0] = 106.0
            return self.ha.states["switch.outlet"]

        with patch("live_panel.time.monotonic", side_effect=lambda: clock[0]), \
             patch.object(self.panel, "read", side_effect=slow_check):
            self.assertEqual(self.action("outlet", "off", confirmation=token), "409 Conflict")
        self.assertEqual(self.ha.posts, [])

    def test_display_entity_must_match_binding(self):
        mapping = Path(self.temp.name) / "tiles.json"
        mapping.write_text(json.dumps([{**TILES[2], "entity": "light.other"}]), encoding="utf-8")
        with self.assertRaises(ValueError):
            load_tiles(mapping)


if __name__ == "__main__":
    unittest.main()
