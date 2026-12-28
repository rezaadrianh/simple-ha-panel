"""Create local access credentials once. Run from the host or container."""
import argparse
import json
import os
import secrets
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", default=os.environ.get("PANEL_DATA_DIR", "data"))
    args = parser.parse_args()
    directory = Path(args.data)
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = directory / "access.json"
    keys = {"admin": secrets.token_urlsafe(24), "panel": secrets.token_urlsafe(24)}
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        print("Access credentials already exist at", path)
        return
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        json.dump(keys, stream, indent=2)
    print("Credentials saved to", path)
    print("Open this private file locally to retrieve the admin and panel passwords.")


if __name__ == "__main__":
    main()
