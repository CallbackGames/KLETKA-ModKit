# Copyright Callback LLP. All Rights Reserved.
"""Double the positive wear of the published crowbar. No original item package is needed."""
import unreal


def plan_addition(plugin_name, name):
    path = "Inventory/Patches/DA_" + (name or "ItemProperties")
    return dict(assets=[path], primary_asset=path, inventory=[0])


def draft_addition(plugin_name, name, content_id):
    path = "/" + plugin_name + "/" + plan_addition(plugin_name, name)["primary_asset"]
    folder, asset_name = path.rsplit("/", 1)
    if unreal.EditorAssetLibrary.does_asset_exist(path) or unreal.find_object(None, path + "." + asset_name):
        raise ValueError("An asset already exists at " + path)
    patch = unreal.AtlasInventoryItemPropertyPatch()
    patch.set_editor_property("item_id", unreal.Name("item_39EFECCE4134A6FBC157A89D3A7A316A"))
    patch.set_editor_property("property", unreal.AtlasInventoryPatchProperty.DURABILITY_COST)
    patch.set_editor_property("operation", unreal.AtlasInventoryPatchOperation.MULTIPLY)
    patch.set_editor_property("operand", 2.0)
    factory = unreal.DataAssetFactory()
    factory.set_editor_property("data_asset_class", unreal.AtlasInventoryContentSet)
    asset = unreal.AssetToolsHelpers.get_asset_tools().create_asset(
        asset_name, folder, unreal.AtlasInventoryContentSet, factory)
    if not asset:
        raise RuntimeError("Could not create " + path)
    asset.set_editor_property("content_id", unreal.Name(content_id + ".ItemProperties." + asset_name))
    asset.set_editor_property("item_property_patches", [patch])
    errors = list(asset.validate_content())
    if errors:
        raise RuntimeError("; ".join(str(error) for error in errors))
    return [asset]


def populate_template(plugin_name, content_id):
    feature = unreal.load_asset(f"/{plugin_name}/{plugin_name}")
    if not isinstance(feature, unreal.GameFeatureData) or list(feature.get_editor_property("actions")):
        raise ValueError("Item Properties needs a new, empty Game Feature Data. Use Add to Existing for a mod in progress.")
    asset, = draft_addition(plugin_name, "", content_id)
    action = unreal.new_object(unreal.AtlasGameFeatureAction_AddInventoryContent, outer=feature)
    action.set_editor_property("content", asset)
    feature.set_editor_property("actions", [action])
    for obj in (asset, feature):
        if not unreal.EditorAssetLibrary.save_loaded_asset(obj, only_if_is_dirty=False):
            raise RuntimeError("Could not save " + obj.get_path_name())
    return dict(plugin=plugin_name, id=content_id, assets=[asset.get_path_name(), feature.get_path_name()],
                primary_asset=asset.get_path_name())
