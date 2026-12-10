# Copyright Callback LLP. All Rights Reserved.
"""Create a background music contribution for an existing or authored biome or room."""
from pathlib import Path
import runpy
import unreal


def create_definition(folder, name, room):
    plugin_name = folder.split("/")[1]
    wave_name = "S_" + name
    rule_name = "DA_" + name
    for asset_name in (wave_name, rule_name):
        if unreal.EditorAssetLibrary.does_asset_exist(folder + "/" + asset_name):
            raise ValueError("An asset already exists at " + folder + "/" + asset_name)
    tools = unreal.AssetToolsHelpers.get_asset_tools()
    make_recording = runpy.run_path(str(Path(__file__).with_name("ModKitSampleAudio.py")))["create_recording"]
    sample = make_recording(folder, plugin_name, tools, wave_name)
    if not isinstance(sample, unreal.SoundWave):
        raise RuntimeError("Could not import the mod's example Sound Wave.")
    factory = unreal.DataAssetFactory()
    factory.set_editor_property("data_asset_class", unreal.LeSoundtrack)
    rule = tools.create_asset(rule_name, folder, unreal.LeSoundtrack, factory)
    if not rule:
        raise RuntimeError("Could not create " + folder + "/" + rule_name)
    rule.set_editor_property("tracks", [sample])
    if room:
        rule.set_editor_property("target", unreal.LeSoundtrackTarget.ROOM)
        rule.set_editor_property("room_package", "/ElevatorCore/World/Floors/Biomes/ResidentialBlock/Generation/Maps/Rooms/LM_RB_Shop")
    else:
        biome = unreal.PrimaryAssetId()
        if not biome.import_text("LeBiomeDataAsset:DAB_ResidentialBlock"):
            raise RuntimeError("Could not read the Residential Block biome ID.")
        rule.set_editor_property("biome_id", biome)
    return [sample, rule]


def draft_addition(folder, name):
    return create_definition(folder, name, False)


def create_template(plugin_name, content_id, room):
    feature = unreal.load_asset("/" + plugin_name + "/" + plugin_name)
    if not isinstance(feature, unreal.GameFeatureData):
        raise ValueError("Could not load Game Feature Data for " + plugin_name)
    kind = "Room" if room else "Biome"
    sample, rule = create_definition("/" + plugin_name + "/Audio/Music/" + kind, kind + "Soundtrack", room)
    action = unreal.new_object(unreal.LeGameFeatureAction_AddSoundtracks, outer=feature)
    action.set_editor_property("soundtracks", [rule])
    feature.set_editor_property("actions", [*feature.get_editor_property("actions"), action])
    for asset in (sample, rule, feature):
        if not unreal.EditorAssetLibrary.save_loaded_asset(asset, only_if_is_dirty=False):
            raise RuntimeError("Failed to save " + asset.get_path_name())
    return {"plugin": plugin_name, "id": content_id, "assets": [sample.get_path_name(), rule.get_path_name()]}


def populate_template(plugin_name, content_id):
    return create_template(plugin_name, content_id, False)
