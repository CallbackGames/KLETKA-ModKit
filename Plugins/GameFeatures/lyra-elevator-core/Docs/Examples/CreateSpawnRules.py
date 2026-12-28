# Copyright Callback LLP. All Rights Reserved.
"""Tweak rolls on existing floors using published identities only."""
import unreal


ROOT = "World/Pranks/Rules"


def plan_addition(plugin_name, name):
    return dict(assets=[ROOT + "/" + name + "/DA_SpawnRules"])


def draft_addition(plugin_name, name, content_id):
    return [create_rules("/" + plugin_name + "/" + ROOT + "/" + name)]


def create_rules(folder):
    if unreal.EditorAssetLibrary.does_asset_exist(folder + "/DA_SpawnRules"):
        raise FileExistsError("Choose a different destination. DA_SpawnRules already exists.")
    biome = unreal.PrimaryAssetId()
    if not biome.import_text("LeBiomeDataAsset:DAB_ResidentialBlock"):
        raise RuntimeError("Could not read the public biome ID.")
    entry = unreal.LeSpawnRule()
    entry.set_editor_property("biome_id", biome)
    entry.set_editor_property("pool", unreal.LePrankPool.ENEMIES)
    entry.set_editor_property("chance_percent", 50.0)
    context = unreal.LeSpawnContext()
    context.set_editor_property("biome_id", biome)
    context.set_editor_property("depth", 3)
    factory = unreal.DataAssetFactory()
    factory.set_editor_property("data_asset_class", unreal.LeSpawnRules)
    asset = unreal.AssetToolsHelpers.get_asset_tools().create_asset("DA_SpawnRules", folder, unreal.LeSpawnRules, factory)
    if not asset:
        raise RuntimeError("Could not create " + folder + "/DA_SpawnRules")
    asset.set_editor_property("rules", [entry])
    asset.set_editor_property("preview_context", context)
    return asset


def addition_actions(feature, assets, content_id):
    action_class = unreal.load_class(None, "/Script/ElevatorCoreContent.LeGameFeatureAction_AddFloorContent")
    if not action_class or not isinstance(feature, unreal.GameFeatureData):
        raise RuntimeError("Could not open Add Floor Content on this feature.")
    action = unreal.new_object(action_class, outer=feature)
    events = unreal.new_object(unreal.LeFloorContentBlock_Events, outer=action)
    events.set_editor_property("spawn_rules", list(assets))
    action.set_editor_property("content_blocks", [events])
    return [action]


def populate_template(plugin_name, content_id):
    feature = unreal.load_asset("/" + plugin_name + "/" + plugin_name)
    if not isinstance(feature, unreal.GameFeatureData):
        raise ValueError("Could not load Game Feature Data for " + plugin_name)
    rules = create_rules("/" + plugin_name + "/" + ROOT)
    actions = addition_actions(feature, [rules], content_id)
    feature.set_editor_property("actions", [*feature.get_editor_property("actions"), *actions])
    for asset in (rules, feature):
        if not unreal.EditorAssetLibrary.save_loaded_asset(asset, only_if_is_dirty=False):
            raise RuntimeError("Could not save " + asset.get_path_name())
    return dict(plugin=plugin_name, id=content_id, assets=[rules.get_path_name(), feature.get_path_name()])
