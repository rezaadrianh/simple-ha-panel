"""Serve trusted Supervisor ingress and optional authenticated LAN HTTPS."""
import json
import os
from pathlib import Path
import signal
import subprocess
import threading

from waitress import create_server
from portable import Portable


def main():
    options = json.loads(Path("/data/options.json").read_text(encoding="utf-8"))
    if options.get("controls_read_only"):
        os.environ["PANEL_CONTROL_READ_ONLY"] = "1"
    panel = Portable("/data")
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
