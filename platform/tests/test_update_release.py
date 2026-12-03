# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Verify the documented stable release format and model filtering."""

import io
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "platform/update"))
from update_release import DOWNLOAD_ROOT, RELEASES_URL, check_releases, newest_compatible, stable_release


def release(version, model="k2-plus", **fields):
    tag = "v" + version
    asset = f"k2-unlocked-{version}.img"
    body = f"""Firmware version: {version}
Supported models: {model}
Update method: firmware
Installer image: {asset}

A short summary.
## Before you update
- Read the guide.
## What's new
- Something changes.
## What's fixed
- See the notes.
## Known issues
- None recorded.
## Technical details
Not included in the display.
"""
    return dict({"tag_name": tag, "body": body, "draft": False, "prerelease": False,
                 "published_at": "2026-01-01T00:00:00Z",
                 "assets": [{"name": asset, "browser_download_url": DOWNLOAD_ROOT + tag + "/" + asset,
                             "size": 512}]}, **fields)


class UpdateReleaseTests(unittest.TestCase):
    def test_package_releases_require_an_enabled_package_path_and_same_major(self):
        candidate = release("1.3.0")
        candidate["body"] = candidate["body"].replace(
            "Update method: firmware\nInstaller image: k2-unlocked-1.3.0.img",
            "Update method: packages")
        candidate["assets"] = []
        self.assertEqual(stable_release(candidate, "k2-plus")["method"], "packages")
        self.assertIsNone(newest_compatible([candidate], "1.2.0", "k2-plus"))
        self.assertIsNone(newest_compatible([candidate], "0.9.0", "k2-plus", methods=("packages",)))
        self.assertEqual(newest_compatible([candidate], "1.2.0", "k2-plus",
                                           methods=("packages",))["id"], "v1.3.0")
    def test_check_reads_release_metadata_from_distribution_endpoint(self):
        def open_response(request, timeout):
            self.assertEqual(request.full_url, RELEASES_URL + "?per_page=100")
            self.assertEqual(timeout, 15)
            return io.BytesIO(json.dumps([release("1.20.0")]).encode())

        self.assertEqual(check_releases("1.10.0", "k2-plus", open_response=open_response)["id"], "v1.20.0")

    def test_selects_latest_stable_release_numerically_for_the_model(self):
        releases = [release("1.9.0"), release("1.10.0"), release("2.0.0", "k2-pro"),
                    release("1.11.0", draft=True), release("3.0.0", prerelease=True),
                    release("4.0.0", published_at=None), release("5.0.0-beta")]
        selected = newest_compatible(releases, "1.8.0", "k2-plus")
        self.assertEqual(selected["id"], "v1.10.0")
        self.assertIn("Before you update", selected["notes"])
        self.assertNotIn("Technical details", selected["notes"])
        self.assertIsNone(newest_compatible(releases, "1.10.0", "k2-plus"))

    def test_rejects_inconsistent_release_notes_and_asset(self):
        candidate = release("1.2.3")
        for broken in (dict(candidate, body=candidate["body"].replace("1.2.3", "1.2.2", 1)),
                       dict(candidate, body=candidate["body"].replace("## Known issues", "## More notes")),
                       dict(candidate, assets=[dict(candidate["assets"][0],
                                                    browser_download_url="https://example.com/image.img")])):
            with self.subTest(broken=broken):
                self.assertIsNone(stable_release(broken, "k2-plus"))
