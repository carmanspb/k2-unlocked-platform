# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Select compatible published stable releases and format their display notes."""

import json
import re
from urllib.request import Request, urlopen

RELEASES_URL = "https://api.github.com/repos/carmanspb/k2-unlocked/releases"
DOWNLOAD_ROOT = "https://github.com/carmanspb/k2-unlocked/releases/download/"
VERSION = re.compile(r"(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})")
ASSET = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,120}\.img")
MODELS = {"k2", "k2-pro", "k2-plus"}
HEADINGS = ["Before you update", "What's new", "What's fixed", "Known issues"]
MAX_RESPONSE = 2 * 1024 * 1024


def version_tuple(version):
    match = VERSION.fullmatch(version) if isinstance(version, str) else None
    return tuple(map(int, match.groups())) if match else None


def stable_release(release, model):
    if not isinstance(release, dict) or release.get("draft") is not False \
            or release.get("prerelease") is not False or not release.get("published_at"):
        return None
    tag, body = release.get("tag_name"), release.get("body")
    if not isinstance(tag, str) or not tag.startswith("v") or version_tuple(tag[1:]) is None \
            or not isinstance(body, str) or not 0 < len(body) <= 32768:
        return None
    lines = body.splitlines()
    if len(lines) < 4 or lines[0] != f"Firmware version: {tag[1:]}" \
            or not lines[1].startswith("Supported models: "):
        return None
    models = [item.strip() for item in lines[1].removeprefix("Supported models: ").split(",")]
    if model not in models or not set(models) <= MODELS or len(set(models)) != len(models):
        return None
    method = lines[2].removeprefix("Update method: ")
    if method not in ("firmware", "packages") or not lines[2].startswith("Update method: "):
        return None
    candidate = {"id": tag, "version": tag[1:], "method": method}
    start = 3
    if method == "firmware":
        filename = lines[3].removeprefix("Installer image: ")
        if not lines[3].startswith("Installer image: ") or not ASSET.fullmatch(filename):
            return None
        url = DOWNLOAD_ROOT + tag + "/" + filename
        assets = release.get("assets")
        if not isinstance(assets, list):
            return None
        matching = [asset for asset in assets if isinstance(asset, dict) and asset.get("name") == filename]
        if len(matching) != 1 or matching[0].get("browser_download_url") != url:
            return None
        size = matching[0].get("size")
        if type(size) is not int or not 0 < size <= 1024 * 1024 * 1024:
            return None
        candidate.update(url=url, size=size)
        start += 1
    notes = []
    for line in lines[start:]:
        if line == "## Technical details":
            break
        notes.append(line)
    headings = [line[3:] for line in notes if line.startswith("## ")]
    if headings != HEADINGS:
        return None
    notes = "\n".join(notes).strip()
    if len(notes.encode()) > 16384:
        return None
    return dict(candidate, notes=notes)


def newest_compatible(releases, installed, model, *, methods=("firmware",)):
    current = version_tuple(installed)
    if current is None or model not in MODELS or not isinstance(releases, list) or len(releases) > 100:
        raise ValueError("Invalid installed version, printer model or release response")
    candidates = (stable_release(entry, model) for entry in releases)
    newer = [entry for entry in candidates if entry
             and entry["method"] in methods and version_tuple(entry["version"]) > current
             and (entry["method"] == "firmware" or version_tuple(entry["version"])[0] == current[0])]
    return max(newer, key=lambda entry: version_tuple(entry["version"]), default=None)


def check_releases(installed, model, *, open_response=urlopen):
    request = Request(RELEASES_URL + "?per_page=100", headers={
        "Accept": "application/vnd.github+json", "User-Agent": "K2-Unlocked-Updater",
    })
    with open_response(request, timeout=15) as response:
        data = response.read(MAX_RESPONSE + 1)
    if len(data) > MAX_RESPONSE:
        raise ValueError("Release response exceeds its size limit")
    return newest_compatible(json.loads(data), installed, model)
