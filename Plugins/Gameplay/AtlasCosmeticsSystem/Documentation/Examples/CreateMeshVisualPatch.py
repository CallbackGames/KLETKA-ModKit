# Copyright Callback LLP. All Rights Reserved.
import unreal


def build_definition(folder, name, patches):
    factory = unreal.DataAssetFactory()
    factory.set_editor_property("data_asset_class", unreal.AtlasMeshVisualPatchSet)
    definition = unreal.AssetToolsHelpers.get_asset_tools().create_asset(
        name, folder, unreal.AtlasMeshVisualPatchSet, factory)
    if not definition:
        raise RuntimeError("Could not create the mesh visual replacement definition.")
    definition.set_editor_property("patches", patches)
    return definition


def create_patch(plugin_name, content_id, patches):
    feature = unreal.load_asset(f"/{plugin_name}/{plugin_name}")
    if not feature or feature.get_editor_property("actions"):
        raise RuntimeError("Visual replacement starter requires an empty Game Feature Data.")
    folder = f"/{plugin_name}/World/Environment/VisualReplacements/Definitions"
    name = "DA_VisualReplacements"
    if unreal.EditorAssetLibrary.does_asset_exist(folder + "/" + name):
        raise RuntimeError("Replacement definition already exists.")
    definition = build_definition(folder, name, patches)
    action = unreal.new_object(unreal.AtlasGameFeatureAction_PatchMeshVisuals, outer=feature)
    action.set_editor_property("replacements", definition)
    feature.set_editor_property("actions", [action])
    for asset in (definition, feature):
        if not unreal.EditorAssetLibrary.save_loaded_asset(asset, only_if_is_dirty=False):
            raise RuntimeError("Could not save " + asset.get_path_name())
    return {"plugin": plugin_name, "id": content_id, "assets": [definition.get_path_name(), feature.get_path_name()]}


def sample_patches():
    patch = unreal.AtlasMeshVisualPatch()
    patch.set_editor_property("target_mesh", "/Engine/BasicShapes/Cube.Cube")
    patch.set_editor_property("operation", unreal.AtlasMeshVisualOperation.MATERIAL)
    patch.set_editor_property("material", unreal.load_asset("/Engine/EngineMaterials/WorldGridMaterial"))
    return [patch]


def draft_addition(folder, name):
    return [build_definition(folder + "/Definitions", "DA_" + name, sample_patches())]


def populate_template(plugin_name, content_id):
    return create_patch(plugin_name, content_id, sample_patches())
