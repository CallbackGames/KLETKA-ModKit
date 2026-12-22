# Copyright Callback LLP. All Rights Reserved.
"""Optional DA recipe. Provider checks happen before the first new asset is created."""
import importlib.util
from pathlib import Path
import unreal

def floor_recipe():
    if not all(hasattr(unreal, name) for name in ('LeDungeonArchitectAuthoringLibrary', 'LeDungeonArchitectFloorGenerationConfig', 'SnapMapAssetFactory')):
        raise RuntimeError('Install compatible Dungeon Architect, enable KLETKA Dungeon Architect Adapter, and restart the editor.')
    path = Path(__file__).with_name('CreateFloorModExample.py')
    spec = importlib.util.spec_from_file_location('_kletka_da_floor_base', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def create_map(package_name, unused_layout_class):
    return unreal.LeDungeonArchitectAuthoringLibrary.create_example_map(package_name)


def plan_addition(plugin_name, name, *, options=None):
    plan = floor_recipe().plan_addition(plugin_name, name, options=options)
    folder = f"World/Floors/Regular/{name}/Rooms/"
    plan["assets"].extend(folder + asset for asset in ("DB_StarterRooms", "Flow_StarterRoom", "L_SquareRoom", "L_LongRoom"))
    return plan


def draft_addition(plugin_name, name, content_id, preset="endless", *, options=None):
    assets = floor_recipe().draft_addition(plugin_name, name, content_id, create_map, preset, options=options)
    folder = f"/{plugin_name}/World/Floors/Regular/{name}/Rooms"
    database, flow = create_rooms(assets[-4], folder)
    return [*assets, database, flow, unreal.load_asset(folder + "/L_SquareRoom"), unreal.load_asset(folder + "/L_LongRoom")]


def addition_actions(feature, assets, content_id, preset="endless"):
    recipe = floor_recipe()
    return [recipe.floor_action(feature, assets[:-4], recipe.placement(preset), content_id + ".floor")]


def create_rooms(floor, folder):
    generation = unreal.new_object(unreal.LeFloorGenerationFragment, outer=floor)
    config = unreal.new_object(unreal.LeDungeonArchitectFloorGenerationConfig, outer=generation)
    config.set_editor_property('dungeon_actor_tag', 'KletkaModDungeon')
    database, failure = unreal.LeDungeonArchitectAuthoringLibrary.create_example_rooms(folder)
    if not database:
        raise RuntimeError(str(failure))
    flow = unreal.AssetToolsHelpers.get_asset_tools().create_asset(
        'Flow_StarterRoom', folder, unreal.SnapMapAsset, unreal.SnapMapAssetFactory())
    if not flow or not unreal.EditorAssetLibrary.save_loaded_asset(flow, only_if_is_dirty=False):
        raise RuntimeError('Could not create the starter flow using the installed Dungeon Architect editor.')
    row = unreal.LeDungeonArchitectBuildConfig()
    row.set_editor_property('module_database', database)
    row.set_editor_property('dungeon_flow_graphs', [flow])
    config.set_editor_property('generation_by_player_count', {1: row})
    generation.set_editor_property('backend_config', config)
    floor.set_editor_property('fragments', [*floor.get_editor_property('fragments'), generation])
    return database, flow


def populate_template(plugin_name, content_id, preset="endless", *, options=None):
    module = floor_recipe()
    result = module.populate_template(plugin_name, content_id, preset, _create_map=create_map, options=options)
    floor = unreal.load_asset('/' + plugin_name + '/World/Floors/Regular/ExampleFloor/DA_Floor')
    folder = '/' + plugin_name + '/World/Floors/Regular/ExampleFloor/Rooms'
    create_rooms(floor, folder)
    if not unreal.EditorAssetLibrary.save_loaded_asset(floor, only_if_is_dirty=False):
        raise RuntimeError('Could not save the new DA floor configuration.')
    return result
