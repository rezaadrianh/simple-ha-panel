"""Serve trusted Supervisor ingress and optional authenticated LAN HTTPS."""
import json
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import threading

from waitress import create_server
from portable import Portable, write_private


def import_migration(data):
    source = Path("/config/migration")
    config, database = source / "config.json", source / "power.sqlite3"
    destination = data / "config.json"
    if destination.exists() or not config.is_file():
        return
    pending_copy = data / "power.sqlite3.incoming"
    try:
        with sqlite3.connect(database.as_uri() + "?mode=ro", uri=True) as original:
            if original.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise ValueError("Invalid migration ledger.")
            with sqlite3.connect(pending_copy) as copy:
                original.backup(copy)
        pending_copy.chmod(0o600)
        pending_copy.replace(data / "power.sqlite3")
        write_private(destination, json.loads(config.read_text(encoding="utf-8")))
    finally:
        pending_copy.unlink(missing_ok=True)


def main():
    options = json.loads(Path("/data/options.json").read_text(encoding="utf-8"))
    if options.get("controls_read_only"):
        os.environ["PANEL_CONTROL_READ_ONLY"] = "1"
    data = Path("/data")
    import_migration(data)
    panel = Portable(data)
    ingress = create_server(
        lambda environ, start: panel.handle(environ, start, True),
        host="0.0.0.0", port=8099, threads=4,
    )
    proxy = None
    try:
        if options.get("lan_https"):
            subprocess.run(["nginx", "-t", "-c", "/app/panel-nginx.conf"], check=True)
            lan = create_server(
                lambda environ, start: panel.handle(environ, start, False),
                host="127.0.0.1", port=18086, threads=4,
                asyncore_loop_timeout=0.5, map={},
            )
            threading.Thread(target=lan.run, daemon=True).start()
            proxy = subprocess.Popen(["nginx", "-c", "/app/panel-nginx.conf", "-g", "daemon off;"])

        def stop(_signal, _frame):
            raise SystemExit(0)

        signal.signal(signal.SIGTERM, stop)
        ingress.run()
    finally:
        if proxy is not None:
            proxy.terminate()
            proxy.wait(timeout=10)


if __name__ == "__main__":
    main()
