#!/bin/sh
set -eu
export PANEL_DATA_DIR=/data
if [ -f /data/options.json ]; then
  python /app/app_options.py
  exec python /app/ha_app.py
else
  python /app/bootstrap.py
fi
exec waitress-serve --listen=0.0.0.0:8099 --threads=4 --call portable:create_app
