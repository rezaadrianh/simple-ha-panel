"""Apply Home Assistant App access settings to private storage at startup."""
import json
from pathlib import Path
from portable import write_private

directory = Path("/data")
options = json.loads((directory / "options.json").read_text(encoding="utf-8"))
keys = {"admin": options["admin_password"], "panel": options["panel_password"]}
if any(len(value) < 16 or not value.isascii() for value in keys.values()):
    raise SystemExit("Use ASCII passwords of at least 16 characters.")
if keys["admin"] == keys["panel"]:
    raise SystemExit("Use different admin and panel passwords.")
write_private(directory / "access.json", keys)
