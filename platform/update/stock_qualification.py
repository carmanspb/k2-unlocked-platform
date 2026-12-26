# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Validate the release-signed stock boot and recovery qualification."""

import json
import re

import pair_storage
from stock_signature import verify_signature

FIELDS = {"schema", "slot", "partitions", "boot_template", "stock_version",
          "evidence_sha256", "trial_route_sha256"}


def decode_qualification(data):
    record = json.loads(data)
    require = pair_storage.require
    require(isinstance(record, dict) and set(record) == FIELDS
            and type(record["schema"]) is int and record["schema"] == 1
            and record["slot"] in ("A", "B"), "Invalid stock recovery qualification")
    for name in ("trial_route_sha256", "evidence_sha256"):
        require(isinstance(record[name], str) and re.fullmatch(r"[0-9a-f]{64}", record[name]),
                "Invalid stock recovery qualification digest")
    version = record["stock_version"]
    require(isinstance(version, str) and re.fullmatch(r"[0-9]+(?:\.[0-9]+){2,3}", version)
            and len(version) <= 32, "Invalid qualified stock version")
    require(tuple(map(int, version.split("."))) >= (1, 1, 5, 5),
            "Qualified K2 Plus installation requires stock firmware 1.1.5.5 or later")
    template = record["boot_template"]
    require(isinstance(template, str) and 0 < len(template) < 2048 and template.isascii()
            and "\n" not in template and "\r" not in template and template.startswith("setenv bootargs ")
            and template.split().count("root=${nand_root}") == 1, "Invalid qualified stock boot template")
    require(isinstance(record["partitions"], dict), "Invalid qualified partition map")
    pair_storage.validate_partition_map(record["partitions"])
    canonical = (json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n").encode()
    require(data == canonical, "Stock recovery qualification is not canonical")
    return record


def load_qualification(path, signature, key, bounded, *, verify=verify_signature):
    data = bounded(path, 16 * 1024)
    proof = bounded(signature, 64)
    verify(data, key, proof)
    return decode_qualification(data)
