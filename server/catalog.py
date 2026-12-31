"""Discover launchable apps through Windows Shell. No shortcut guessing."""
from __future__ import annotations

import os
from win32com.client import Dispatch


def applications(query: str = "") -> list[dict]:
    items = Dispatch("Shell.Application").NameSpace("shell:AppsFolder").Items()
    results = {}
    for item in items:
        try:
            name = str(item.Name or "").strip()
            key = str(item.Path or "").strip()
        except Exception:
            continue
        if name and key and query.casefold() in f"{name} {key}".casefold():
            results[key] = {"name": name, "command": "app:" + key}
    return sorted(results.values(), key=lambda app: app["name"].casefold())


def launch(command: str, check) -> dict:
    if not any(a["command"] == command for a in applications()):
        raise ValueError("Unknown app. Use the exact command from list_apps.")
    check()
    os.startfile("shell:AppsFolder\\" + command[4:])
    return {"mode": "apps_folder", "launched": command, "pid": None}
