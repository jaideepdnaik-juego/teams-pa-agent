"""Build the Teams app package (manifest.zip) to upload into Teams.

Usage:  python scripts/build_app_package.py
Reads CLIENT_ID (and optionally TEAMS_APP_ID) from .env, fills in the manifest,
and writes appPackage/build/pa-agent.zip.
"""

from __future__ import annotations

import json
import os
import uuid
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "appPackage"
OUT = PKG / "build"


def read_env(path: Path) -> dict[str, str]:
    env: dict[str, str] = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip('"').strip("'")
    env.update({k: v for k, v in os.environ.items() if k in {"CLIENT_ID", "TEAMS_APP_ID"}})
    return env


def main() -> None:
    env = read_env(ROOT / ".env")
    bot_id = env.get("CLIENT_ID")
    if not bot_id:
        raise SystemExit("CLIENT_ID is missing. Set it in .env first.")
    # A stable app ID derived from the bot ID, so re-uploads update the same app.
    app_id = env.get("TEAMS_APP_ID") or str(uuid.uuid5(uuid.NAMESPACE_URL, f"pa-agent/{bot_id}"))

    manifest = (PKG / "manifest.json").read_text(encoding="utf-8")
    manifest = manifest.replace("${{BOT_ID}}", bot_id).replace("${{TEAMS_APP_ID}}", app_id)
    json.loads(manifest)  # sanity check

    OUT.mkdir(parents=True, exist_ok=True)
    target = OUT / "pa-agent.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", manifest)
        z.write(PKG / "color.png", "color.png")
        z.write(PKG / "outline.png", "outline.png")
    print(f"Built {target}  (Teams app id {app_id})")


if __name__ == "__main__":
    main()
