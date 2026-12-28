# Copyright Callback LLP. All Rights Reserved.
"""Selection checks invoked on the authority pawn of an active ModKit preview."""
import json
import re
import time
from pathlib import Path


def field(obj, key):
    return obj.get_editor_property(key)


def perk_check(u, asset):
    # The perk owner supplies the exact source definition and grant metadata.
    grants = u.RoPerkGrantLibrary
    api = u.get_default_object(u.AtlasContentAuthoringOptions)
    handle = owner = None
    samples = []
    deadline = 0
    waiting_since = None

    def snapshot():
        values = {}
        for attribute in owner.get_all_attributes():
            value, found = owner.get_gameplay_attribute_value(attribute)
            if found:
                values[attribute.export_text()] = value
        return values

    def tick(world, pawn):
        nonlocal owner, handle, deadline, waiting_since
        if handle is None:
            if waiting_since is None:
                waiting_since = time.monotonic()
            owner = u.AbilitySystemLibrary.get_ability_system_component(pawn)
            if not owner or not api.call_method("IsPreviewAvatarReady", (owner, pawn)):
                if time.monotonic() - waiting_since > 10:
                    raise ValueError("No initialized ability system on this pawn. Choose a player experience with an ability system.")
                return
            if u.GameplayStatics.get_time_seconds(world) < 1:
                return
            selection = u.RoguelikePerkBlueprintLibrary.describe_direct_perk(asset)
            samples.append(snapshot())
            handle = grants.give_selected_perk(owner, selection, 1, -1, u.GameplayTag())
            deadline = time.monotonic() + 1
            return
        if time.monotonic() < deadline:
            return
        if len(samples) == 1:
            try:
                state = api.call_method("PreviewGrantState", (owner, handle))
                if state == "absent" or grants.get_definition_for_perk_handle(owner, handle) != asset:
                    raise ValueError("The chosen perk was not granted to the test player. Check the ability fragment and activation policy.")
                samples.append(snapshot())
                samples.append(str(state))
            finally:
                owner.clear_ability(handle)
            deadline = time.monotonic() + 0.25
            return
        if api.call_method("PreviewGrantState", (owner, handle)) != "absent":
            raise ValueError("The grant is still present after removal. Check the ability's cancellation and end handling.")
        before, during, state = samples
        after = snapshot()
        lines = [f"{asset.get_name()} was {state}, then removed.",
                 "Attributes before, during and after the grant"]
        for key in sorted(before.keys() | during.keys() | after.keys()):
            values = [sample.get(key) for sample in (before, during, after)]
            if values[0] != values[1] or values[1] != values[2]:
                label = re.search(r'AttributeName="([^"]+)"', key)
                lines.append((label.group(1) if label else key) + "   " + " → ".join(map(str, values)))
        if len(lines) == 2:
            lines.append("No attribute changes observed. Triggered effects need a separate gameplay test.")
        return "\n".join(lines)
    return tick


def audition(u, asset):
    """Audio is independent of the installed shop, biome and room registries."""
    kind = str(asset.get_class().get_name())
    if kind == "AtlasInventoryItemDefinition":
        tape = next((f for f in field(asset, "fragments") if isinstance(f, u.InventoryFragment_TapeDeckCassette)), None)
        if not tape:
            return None
        track = field(tape, "exact_track_asset")
        if not track:
            return "This cassette uses automatic track selection. Choose a recording to preview it or test the tape deck in the game."
        return audition(u, track)
    if kind == "LeSoundtrack":
        sounds = list(field(asset, "tracks"))
        room = field(asset, "target") == u.LeSoundtrackTarget.ROOM
        target = field(asset, "room_package" if room else "biome_id")
        label = "Music target " + (str(target) if room else str(field(target, "primary_asset_name")))
    elif kind == "AtlasSoundPatchSet":
        rows = list(field(asset, "patches"))
        sounds = [field(row, "recording") for row in rows]
        label = "Replacement for " + str(field(rows[0], "target")) if rows else "No targets"
    elif kind == "RoRadioTrackDataAsset":
        sounds = [field(asset, "sound")]
        label = str(field(asset, "track_display_name"))
    elif isinstance(asset, u.SoundBase):
        sounds, label = [asset], asset.get_name()
    else:
        return None
    if not sounds or not all(isinstance(s, u.SoundBase) for s in sounds):
        raise ValueError(f"{asset.get_name()} has missing recordings. Assign a playable sound to each track.")
    api = u.get_default_object(u.AtlasContentAuthoringOptions)
    played = api.call_method("AuditionRecording", (sounds[0],))
    playback = "Previewing " + sounds[0].get_name() if played else "Audio preview unavailable in this editor"
    return f"{label} — {len(sounds)} recording(s) resolved. {playback}. Test automatic playback and transitions in the game."


def preview(u, asset, feature):
    kind = str(asset.get_class().get_name())
    if kind == "RoguelikePerkDefinition":
        return perk_check(u, asset)

    if kind == "RoNoteDataAsset":
        def note(world, pawn):
            body = str(field(asset, "description")).strip()
            if not body:
                raise ValueError("This note has no readable text.")
            primary = u.SystemLibrary.get_primary_asset_id_from_object(asset)
            if u.SystemLibrary.get_object_from_primary_asset_id(primary) != asset:
                raise ValueError("The note is not registered. Check the feature's primary asset scan.")
            return f"{asset.get_note_display_name()}\n\n{body}\n\nRandom placement: {asset.allows_random_placement(primary)}\nPickup: {field(asset, 'pickuppable')}"
        return note

    if kind == "LeCageOptionDefinition":
        def cabin(world, pawn):
            option = field(asset, "option")
            category = field(option, "kind")
            plugin = feature.get_path_name().split("/")[1]
            root = Path(u.Paths.convert_relative_path_to_full(u.Paths.project_dir())) / "Plugins/GameFeatures" / plugin
            manifest = json.loads((root / "ams_manifest.json").read_text(encoding="utf-8-sig"))
            key = (manifest["contentId"] + ":" + str(field(option, "key"))).casefold()
            entries = u.get_engine_subsystem(u.LeCageCatalog).get_elevator_options(category)
            current = next((entry for entry in entries if str(field(entry, "id")).casefold() == key), None)
            if not current:
                raise ValueError("This option is missing from the active elevator catalog. Check the feature action and key.")
            if category == u.LeCageOptionKind.SKIN:
                rows = [f"{key} — {field(current, key).get_name()}" for key in ("metal", "wood", "brick") if field(current, key)]
            else:
                rows = [f"Rank {i}: {field(r, 'cogs')} cogs, bonus {field(r, 'bonus')}" for i, r in enumerate(field(current, "ranks"), 1)]
            if not rows:
                raise ValueError("The active option has no ranks or custom surfaces.")
            return "Active in the elevator catalog\n" + "\n".join(rows) + "\nTest purchases and persistence in the game."
        return cabin
    return None
