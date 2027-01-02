# Copyright (c) 2026-2027 Callback LLP
# SPDX-License-Identifier: MIT
"""Review a proposed store selection locally. Never contact stores or create items."""
import argparse
import hashlib
import json
from pathlib import Path
import re


STORE_LABELS = {"SteamWorkshop": "Steam Workshop", "ModIo": "mod.io"}


def numeric_id(value, label, optional=False):
    value = str(value).strip()
    if optional and not value:
        return ""
    if not re.fullmatch(r"[1-9][0-9]{0,19}", value) or int(value) > 2**64-1:
        raise ValueError(label + " must be a positive numeric store ID.")
    return value


def target_key(settings, provider, content, platform):
    # Keep the original StoreTargets keys. mod.io shares a page across platforms.
    namespace = provider + ":" + settings[provider]["GameId"] + ":" + content
    if provider == "SteamWorkshop" and platform != "Win64":
        namespace += ":" + platform
    return hashlib.sha256(namespace.encode()).hexdigest()


def review_target(references, saved, uploaded_item, previous, previous_pin, version, pin):
    bindings = set(references)
    if saved:
        bindings.add(saved)
    if uploaded_item:
        bindings.add(uploaded_item)
    conflict = len(bindings) > 1
    item = "" if conflict else next(iter(bindings), "")
    current = bool(previous and previous == version and pin and pin == previous_pin and not conflict)
    if conflict:
        status = "Check conflicting item IDs"
    elif not previous:
        status = "No local upload receipt"
    elif current:
        status = "This build uploaded"
    elif previous != version:
        status = "Different version"
    else:
        status = "Different build, increase version" if pin else "Version matches, cook unverified"
    return dict(Item=item, Version=previous, Current=current, Status=status, Conflict=conflict)


def batch_targets(panel, selected):
    """Keep distinct page identities and force review for every destination."""
    plan = []
    for store, label in STORE_LABELS.items():
        if store not in selected:
            continue
        row = panel["Stores"][store]
        item = numeric_id(selected[store], label, optional=True)
        if row["Conflict"] or (row["Item"] and row["Item"] != item):
            raise ValueError(f"{label} has an existing binding. Check the item ID before continuing.")
        plan.append((store, item))
    if not plan:
        raise ValueError("Choose at least one store.")
    return plan


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("request", type=Path, help="Local JSON containing Stores and Selected")
    args = parser.parse_args()
    try:
        request = json.loads(args.request.read_text(encoding="utf-8-sig"))
        selected = request["Selected"]
        if not isinstance(selected, dict) or set(selected) - STORE_LABELS.keys():
            raise ValueError("Select SteamWorkshop or ModIo.")
        plan = batch_targets(request, selected)
    except (OSError, ValueError, TypeError, KeyError) as error:
        parser.error(str(error))
    print(json.dumps({"dry_run": True, "targets": dict(plan)}))


if __name__ == "__main__":
    main()
