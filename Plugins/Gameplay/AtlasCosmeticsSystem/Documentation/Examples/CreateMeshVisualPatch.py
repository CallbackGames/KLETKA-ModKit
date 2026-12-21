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


def skeletal_patch(original_path, mesh, *, retargeter=None, animation_blueprint=None):
    """Supply a replacement Skeletal Mesh. By default it follows matching bones by name.

    For different rigs pass an IK Retargeter from the original rig to the replacement
    or an Animation Blueprint asset authored for the replacement skeleton. Keep
    gameplay logic and gameplay notifies out of the cosmetic Animation Blueprint.
    """
    if retargeter and animation_blueprint:
        raise ValueError("Choose either an IK Retargeter or an Animation Blueprint.")
    patch = unreal.AtlasMeshVisualPatch()
    patch.set_editor_property("target_mesh", original_path)
    patch.set_editor_property("operation", unreal.AtlasMeshVisualOperation.SKELETAL_MESH)
    patch.set_editor_property("skeletal_mesh", mesh)
    if retargeter:
        patch.set_editor_property("animation_mode", unreal.AtlasMeshVisualAnimation.RETARGET)
        patch.set_editor_property("retargeter", retargeter)
    elif animation_blueprint:
        patch.set_editor_property("animation_mode", unreal.AtlasMeshVisualAnimation.CUSTOM_ANIMATION)
        patch.set_editor_property("animation_blueprint", animation_blueprint.generated_class())
    return patch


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
