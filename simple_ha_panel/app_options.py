"""Apply Home Assistant App access settings to private storage at startup."""
import json
import secrets
from pathlib import Path
from portable import write_private

directory = Path("/data")
options = json.loads((directory / "options.json").read_text(encoding="utf-8"))
stored = directory / "access.json"
previous = json.loads(stored.read_text(encoding="utf-8")) if stored.exists() else {}
keys = {name: options.get(name + "_password") or previous.get(name) or secrets.token_urlsafe(32)
        for name in ("admin", "panel")}
if any(len(value) < 16 or not value.isascii() for value in keys.values()):
    raise SystemExit("Legacy passwords must contain at least 16 ASCII characters.")
if keys["admin"] == keys["panel"]:
    raise SystemExit("Use different admin and panel passwords.")
write_private(directory / "access.json", keys)
