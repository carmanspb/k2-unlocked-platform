# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Verify the updater gate with Klipper status fixtures from the local API."""

from pathlib import Path
import runpy
import sys
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / path) for path in ("platform/update", "shared", "platform/services/platform")]


class PrinterIdle(unittest.TestCase):
    def setUp(self):
        self.idle = runpy.run_path(str(ROOT / "platform/services/platform/firmware-update"))["printer_idle"]
        self.heaters = sorted(self.idle.__globals__["REQUIRED_HEATERS"]) + ["heater_generic auxiliary"]
        self.status = {"webhooks": {"state": "ready"}, "print_stats": {"state": "standby"},
                       "idle_timeout": {"state": "Idle"},
                       "motion_report": {"live_velocity": 0, "live_extruder_velocity": 0},
                       "heaters": {"available_heaters": self.heaters.copy()},
                       **{name: {"target": 0} for name in self.heaters}}

    def check(self):
        query = Mock(side_effect=[{"status": {"heaters": {"available_heaters": self.heaters}}},
                                  {"status": self.status}])
        with patch.dict(self.idle.__globals__, {"query": query}):
            result = self.idle()
        return result, query

    def test_all_configured_heaters_must_report_zero(self):
        idle, query = self.check()
        self.assertTrue(idle)
        objects = query.call_args.args[1]["objects"]
        self.assertEqual(objects["heater_generic auxiliary"], ["target"])
        for target in (35, False, "0"):
            with self.subTest(target=target):
                self.status["heater_generic auxiliary"]["target"] = target
                self.assertFalse(self.check()[0])

    def test_uncertain_heater_state_blocks_update(self):
        self.status["heaters"]["available_heaters"].pop()
        self.assertFalse(self.check()[0])
        self.heaters.remove("heater_bed")
        idle, query = self.check()
        self.assertFalse(idle)
        query.assert_called_once()
