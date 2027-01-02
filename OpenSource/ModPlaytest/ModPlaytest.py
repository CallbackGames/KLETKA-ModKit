# Copyright (c) 2026-2027 Callback LLP
# SPDX-License-Identifier: MIT
"""Compare exported test profiles offline. Launching players stays in the SDK."""
import argparse
import json
from pathlib import Path
import re


SCENARIOS = {"Single", "Pair", "HostOnly", "MissingDependency", "LateJoin", "Upgrade"}


def key(row):
    return row["ContentId"].casefold()


def scenarios_for(main):
    network = main.get("network", {})
    scenarios = ["Single"]
    if main.get("multiplayerScope") != "OfflineOnly":
        scenarios.extend(["Pair", "LateJoin"])
        if network.get("bCosmeticOnly") and not network.get("bClientRequired") and not network.get("bServerRequired"):
            scenarios.append("HostOnly")
        if main.get("dependencies"):
            scenarios.append("MissingDependency")
    return scenarios


def read_profile(path, reader=None):
    path = Path(path)
    if path.stat().st_size > 4 * 1024 * 1024:
        raise ValueError("This file is too large for a test profile.")
    plan = reader(path) if reader else json.loads(path.read_text(encoding="utf-8-sig"))
    if (not isinstance(plan, dict) or plan.get("Format") != "AtlasTestProfile/1"
            or not isinstance(plan.get("Mods"), list) or not isinstance(plan.get("Target"), str)
            or not isinstance(plan.get("Platform"), str) or not plan["Platform"]):
        raise ValueError("Select a JSON file created with Export Profile.")
    seen = set()
    for row in plan["Mods"]:
        if (not isinstance(row, dict) or not isinstance(row.get("ContentId"), str)
                or not re.fullmatch(r"[a-zA-Z0-9_.-]+", row["ContentId"])
                or key(row) in seen or not isinstance(row.get("Version"), str)
                or row.get("Platform") != plan["Platform"]
                or not isinstance(row.get("Receipts"), dict)
                or not isinstance(row["Receipts"].get(plan["Platform"]), str)
                or not re.fullmatch("[a-f0-9]{64}", row["Receipts"][plan["Platform"]])):
            raise ValueError("Malformed or duplicate package in the profile.")
        seen.add(key(row))
    if not seen or plan["Target"].casefold() not in seen:
        raise ValueError("Missing profile target.")
    return plan


def differences(expected, actual):
    changes = []
    for field in ("Target", "Platform"):
        if expected[field] != actual[field]:
            changes.append(f"{field}: expected {expected[field]}, got {actual[field]}")
    before, after = ({key(m): m for m in plan["Mods"]} for plan in (expected, actual))
    for identity, row in before.items():
        local = after.get(identity)
        if not local:
            changes.append(f"{identity} {row['Version']} missing locally")
        elif row["Version"] != local["Version"]:
            changes.append(f"{identity}: expected {row['Version']}, got {local['Version']}")
        elif row["Receipts"][row["Platform"]] != local["Receipts"][local["Platform"]]:
            changes.append(f"{identity}: same version, different package receipt")
        elif any(row.get(field) != local.get(field) for field in ("Requires", "Entitlement")):
            changes.append(f"{identity}: dependency or entitlement requirements changed")
    changes.extend(f"{i}: additional local package" for i in sorted(after.keys() - before.keys()))
    return changes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("expected", type=Path)
    parser.add_argument("actual", type=Path)
    args = parser.parse_args()
    try:
        changes = differences(read_profile(args.expected), read_profile(args.actual))
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps({"match": not changes, "changes": changes}))
    return int(bool(changes))


if __name__ == "__main__":
    raise SystemExit(main())
