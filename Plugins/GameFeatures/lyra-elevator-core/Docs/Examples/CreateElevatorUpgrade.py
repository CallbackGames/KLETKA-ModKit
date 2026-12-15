# Copyright Callback LLP. All Rights Reserved.
"""Public data-only elevator contributions. No references to retail Blueprints."""
import unreal as u


def definition(folder, name, preset):
    factory = u.DataAssetFactory()
    factory.set_editor_property("data_asset_class", u.LeCageOptionDefinition)
    asset = u.AssetToolsHelpers.get_asset_tools().create_asset(
        "DA_" + name, folder + "/Definitions", u.LeCageOptionDefinition, factory)
    if not asset:
        raise RuntimeError("Could not create the elevator option " + name)
    option = u.LeCageOption()
    option.set_editor_property("key", name)
    if preset == "skin":
        option.set_editor_property("kind", u.LeCageOptionKind.SKIN)
        option.set_editor_property("display_name", u.Text("Grid cabin"))
        material = u.load_asset("/Engine/EngineMaterials/WorldGridMaterial")
        if not material:
            raise RuntimeError("Missing engine sample material.")
        option.set_editor_property("metal", material)
    else:
        title, detail, amount = {
            "max_weight": ("Cargo racks", "+5 carrying capacity per level", 5.0),
            "max_fuel": ("Reserve tank", "+10 fuel capacity per level", 10.0),
            "scanner_distance": ("Long-range scanner", "+100 scan distance per level", 100.0)
        }[preset]
        option.set_editor_property("attribute", getattr(u.LeCageBonus, preset.upper()))
        option.set_editor_property("display_name", u.Text(title))
        option.set_editor_property("description", u.Text(detail))
        ranks = []
        for cost in (1, 2, 3):
            rank = u.LeCageUpgradeRank()
            rank.set_editor_property("cogs", cost)
            rank.set_editor_property("bonus", amount)
            ranks.append(rank)
        option.set_editor_property("ranks", ranks)
    asset.set_editor_property("option", option)
    return asset


def draft_addition(folder, name, preset="max_weight"):
    return [definition(folder, name, preset)]


def populate_template(plugin_name, content_id, preset="max_weight"):
    base = "/" + plugin_name
    feature = u.load_asset(base + "/" + plugin_name)
    if not feature:
        factory = u.DataAssetFactory()
        factory.set_editor_property("data_asset_class", u.GameFeatureData)
        feature = u.AssetToolsHelpers.get_asset_tools().create_asset(plugin_name, base, u.GameFeatureData, factory)
    if not feature:
        raise RuntimeError("Missing Game Feature Data for " + plugin_name)
    name = "CabinFinish" if preset == "skin" else "CabinUpgrade"
    asset = definition(base + "/World/Environment/" + name, name, preset)
    action = u.new_object(u.LeGameFeatureAction_AddCageOption, outer=feature)
    action.set_editor_property("definition", asset)
    feature.set_editor_property("actions", list(feature.get_editor_property("actions")) + [action])
    for obj in (asset, feature):
        if not u.EditorAssetLibrary.save_loaded_asset(obj, only_if_is_dirty=False):
            raise RuntimeError("Cannot save " + obj.get_path_name())
    return dict(plugin=plugin_name, id=content_id, assets=[asset.get_path_name(), feature.get_path_name()])
