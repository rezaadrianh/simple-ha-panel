"""Inspect or acknowledge pending power actions from private storage."""
import argparse
import json
import os
import sqlite3
import time
from pathlib import Path

from portable import Portable

parser = argparse.ArgumentParser()
parser.add_argument("--acknowledge")
parser.add_argument("--confirm-physical-check", action="store_true")
args = parser.parse_args()
app = Portable(os.environ.get("PANEL_DATA_DIR", "data"))
if not app.panel:
    raise SystemExit("Panel is not configured.")
ledger = app.panel.ledger
rows = ledger.pending()
if not args.acknowledge:
    for row in rows:
        print(row[0], row[1], row[3], "expected=" + str(row[4]), "age=" + str(int(time.time() - row[5])))
else:
    row = next((r for r in rows if r[0] == args.acknowledge), None)
    if not args.confirm_physical_check or not row or time.time() - row[5] < 180:
        raise SystemExit("Require a physical check and a pending action at least 180 seconds old.")
    if app.panel.feedback_state(row[3]) not in {"on", "off"}:
        raise SystemExit("Feedback is not fresh and known.")
    with sqlite3.connect(ledger.path) as db:
        db.execute("UPDATE actions SET status='acknowledged' WHERE id=? AND status='pending'", (row[0],))
    print("Acknowledged. No device command sent.")
