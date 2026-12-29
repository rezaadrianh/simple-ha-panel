"""Serve trusted Supervisor ingress and optional authenticated LAN HTTPS."""
import json
import hashlib
import os
from pathlib import Path
import signal
import socket
import sqlite3
import subprocess
import threading
import time

from waitress import create_server
from portable import Portable, write_private
from wizard_app import WizardApp


def proxy_listening(process, timeout=2):
    deadline = time.monotonic() + timeout
    while process.poll() is None and time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", 18443), timeout=0.2):
                return True
        except OSError:
            time.sleep(0.05)
    return False


def import_migration(data, read_only):
    source = Path("/config/migration")
    config, database = source / "config.json", source / "power.sqlite3"
    destination = data / "config.json"
    activation = source / "activation.sqlite3"
    receipt = data / "activation.sha256"
    refresh = not read_only and activation.is_file()
    if refresh:
        digest = hashlib.sha256(activation.read_bytes()).hexdigest()
        if receipt.exists() and receipt.read_text(encoding="ascii") == digest:
            return
        database = activation
    elif destination.exists() or not config.is_file():
        return
    pending_copy = data / "power.sqlite3.incoming"
    try:
        with sqlite3.connect(database.as_uri() + "?mode=ro", uri=True) as original:
            if original.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise ValueError("Invalid migration ledger.")
            if refresh and original.execute(
                "SELECT 1 FROM actions WHERE status = 'pending' LIMIT 1"
            ).fetchone():
                raise ValueError("A pending power action prevents activation.")
            with sqlite3.connect(pending_copy) as copy:
                original.backup(copy)
        pending_copy.chmod(0o600)
        for suffix in ("-wal", "-shm", "-journal"):
            (data / ("power.sqlite3" + suffix)).unlink(missing_ok=True)
        pending_copy.replace(data / "power.sqlite3")
        if not destination.exists():
            write_private(destination, json.loads(config.read_text(encoding="utf-8")))
        if refresh:
            receipt.write_text(digest, encoding="ascii")
    finally:
        pending_copy.unlink(missing_ok=True)


def main():
    os.environ["PANEL_INGRESS"] = "1"
    options = json.loads(Path("/data/options.json").read_text(encoding="utf-8"))
    if options.get("controls_read_only"):
        os.environ["PANEL_CONTROL_READ_ONLY"] = "1"
    data = Path("/data")
    import_migration(data, options.get("controls_read_only", False))
    panel = WizardApp(Portable(data))
    ingress = create_server(
        lambda environ, start: panel.handle(environ, start, True),
        host="0.0.0.0", port=8099, threads=4,
    )
    proxy = None
    try:
        if options.get("lan_https"):
            check = subprocess.run(["nginx", "-t", "-c", "/app/panel-nginx.conf"],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if check.returncode:
                print("LAN HTTPS unavailable. Check the certificate files. Ingress remains active.", flush=True)
            else:
                lan = create_server(
                    lambda environ, start: panel.handle(environ, start, False),
                    host="127.0.0.1", port=18086, threads=4,
                    asyncore_loop_timeout=0.5, map={},
                )
                threading.Thread(target=lan.run, daemon=True).start()
                proxy = subprocess.Popen(["nginx", "-c", "/app/panel-nginx.conf", "-g", "daemon off;"])
                panel.lan_listener_ready = proxy_listening(proxy)
                if not panel.lan_listener_ready:
                    print("LAN HTTPS proxy did not start listening. Ingress remains active.", flush=True)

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
