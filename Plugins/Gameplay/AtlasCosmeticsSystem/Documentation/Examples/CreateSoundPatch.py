# Copyright Callback LLP. All Rights Reserved.
"""Build a playable replacement without importing any private game content."""
import math
from pathlib import Path
import struct
import tempfile
import wave

import unreal


def draft_addition(folder, name):
    tools = unreal.AssetToolsHelpers.get_asset_tools()
    factory = unreal.DataAssetFactory()
    factory.set_editor_property("data_asset_class", unreal.AtlasSoundPatchSet)
    definition = tools.create_asset("DA_" + name, folder + "/Definitions", unreal.AtlasSoundPatchSet, factory)
    if not definition:
        raise RuntimeError("Could not create Sound Replacements.")
    labels = definition.call_method("GetSoundTargets")
    if not labels:
        raise RuntimeError("No sound targets available. Check the project's SoundReplacementTargets.txt.")

    # A quiet, short switch click makes the sample easy to identify.
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / ("S_" + name + ".wav")
        with wave.open(str(path), "wb") as stream:
            stream.setparams((1, 2, 22050, 0, "NONE", "not compressed"))
            stream.writeframes(b"".join(struct.pack("<h", int(7500 * math.exp(-i / 340) *
                                                          math.sin(i * 0.39))) for i in range(4410)))
        task = unreal.AssetImportTask()
        task.filename = str(path)
        task.destination_path = folder + "/Recordings"
        task.automated = True
        task.save = False
        tools.import_asset_tasks([task])
        sound = next((obj for obj in task.get_objects() if isinstance(obj, unreal.SoundWave)), None)
    if not sound:
        raise RuntimeError("Could not import the sample recording.")
    patch = unreal.AtlasSoundPatch()
    patch.set_editor_property("target", labels[0])
    patch.set_editor_property("recording", sound)
    definition.set_editor_property("patches", [patch])
    return [sound, definition]


def populate_template(plugin_name, content_id):
    feature = unreal.load_asset(f"/{plugin_name}/{plugin_name}")
    if not feature or feature.get_editor_property("actions"):
        raise RuntimeError("Sound replacement starter requires an empty Game Feature Data.")
    folder = f"/{plugin_name}/Audio/SoundReplacements"
    for path in ("/Definitions/DA_SoundReplacements", "/Recordings/S_SoundReplacements"):
        if unreal.EditorAssetLibrary.does_asset_exist(folder + path):
            raise RuntimeError("The starter already exists. Edit it or choose a new name.")
    sound, definition = draft_addition(folder, "SoundReplacements")
    action = unreal.new_object(unreal.AtlasGameFeatureAction_PatchSounds, outer=feature)
    action.set_editor_property("replacements", definition)
    feature.set_editor_property("actions", [action])
    assets = [sound, definition, feature]
    for asset in assets:
        if not unreal.EditorAssetLibrary.save_loaded_asset(asset, only_if_is_dirty=False):
            raise RuntimeError("Could not save " + asset.get_path_name())
    return {"plugin": plugin_name, "id": content_id, "assets": [asset.get_path_name() for asset in assets]}
