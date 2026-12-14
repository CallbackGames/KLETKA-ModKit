# Copyright Callback LLP. All Rights Reserved.
import importlib.util
import unreal
from pathlib import Path


def owner():
    spec = importlib.util.spec_from_file_location('_capability', Path(__file__).with_name('CapabilityModStarter.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def plan_addition(plugin_name, name):
    folder = owner().owner_recipe().entity_folder("WorldActor", name)
    return dict(assets=[folder + "/B_ExampleWorldActor"], inventory=[])


def draft_addition(plugin_name, name, content_id):
    path = plan_addition(plugin_name, name)["assets"][0]
    folder, asset_name = ("/" + plugin_name + "/" + path).rsplit("/", 1)
    factory = unreal.BlueprintFactory()
    factory.set_editor_property("parent_class", unreal.Actor)
    bp = unreal.AssetToolsHelpers.get_asset_tools().create_asset(asset_name, folder, unreal.Blueprint, factory)
    if not bp:
        raise RuntimeError("Cannot create the elevator addon at " + folder)
    # Keep unit scale on the root so changing the example mesh never moves child components.
    marker = owner().component(bp, unreal.StaticMeshComponent, "AddonMarker")
    marker.set_editor_property("static_mesh", unreal.load_asset("/Engine/BasicShapes/Cube"))
    marker.set_editor_property("relative_scale3d", unreal.Vector(0.16, 0.16, 0.16))
    marker.set_editor_property("mobility", unreal.ComponentMobility.MOVABLE)
    marker.set_collision_enabled(unreal.CollisionEnabled.NO_COLLISION)
    if not unreal.BlueprintEditorLibrary.compile_blueprint(bp):
        raise RuntimeError("Cannot compile the elevator addon.")
    defaults = unreal.get_default_object(bp.generated_class())
    defaults.set_editor_property("replicates", True)
    defaults.set_editor_property("replicate_movement", True)
    defaults.set_editor_property("always_relevant", True)
    return [bp]


def site_target(preset):
    site = getattr(unreal.LeCageDeviceSite, preset.upper(), None)
    if site is None:
        raise ValueError("Unknown elevator attachment site: " + preset)
    return unreal.LeCageDeviceContentLibrary.get_device_addon_target(site)


def addition_actions(feature, assets, content_id, preset="scanner"):
    _, tags = site_target(preset)
    # Leave the advanced GUID empty. Modders can retarget in Details by editing just the tag.
    rule = unreal.AtlasActorPlacementRule()
    rule.set_editor_property("target_tags", unreal.GameplayTagLibrary.make_gameplay_tag_query_match_any_tags(tags))
    rule.set_editor_property("operation", unreal.AtlasActorPlacementOperation.ADD)
    rule.set_editor_property("actor_class", assets[0].generated_class())
    offset = {"cabin_floor": (0, 0, 8), "cabin_ceiling": (0, 0, -8)}.get(preset, (8, 0, 0))
    rule.set_editor_property("offset", unreal.Transform(location=unreal.Vector(*offset)))
    action = unreal.new_object(unreal.AtlasGameFeatureAction_AddActorPlacements, outer=feature)
    action.set_editor_property("rules", [rule])
    return [action]


def populate_template(plugin_name, content_id, preset="scanner"):
    target, _ = site_target(preset)
    feature = unreal.load_asset("/" + plugin_name + "/" + plugin_name)
    if not feature:
        factory = unreal.DataAssetFactory()
        factory.set_editor_property("data_asset_class", unreal.GameFeatureData)
        feature = unreal.AssetToolsHelpers.get_asset_tools().create_asset(
            plugin_name, "/" + plugin_name, unreal.GameFeatureData, factory)
    if not feature:
        raise RuntimeError("Cannot create the elevator Game Feature.")
    assets = draft_addition(plugin_name, "", content_id)
    actions = addition_actions(feature, assets, content_id, preset)
    feature.set_editor_property("actions", list(feature.get_editor_property("actions")) + actions)
    return owner().finish(dict(assets=[], device_target=str(target), site=preset), assets + [feature])
