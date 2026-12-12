# Copyright Callback LLP. All Rights Reserved.
"""Register an editable note with the pool read by KLETKA's paper actors."""
import unreal


def register_collectible(feature, asset, cls, type_name):
    scan = unreal.PrimaryAssetTypeInfo()
    scan.set_editor_property("primary_asset_type", type_name)
    scan.set_editor_property("asset_base_class", cls)
    scan.set_editor_property("specific_assets", [unreal.SoftObjectPath(asset.get_path_name())])
    scans = list(feature.get_editor_property("primary_asset_types_to_scan"))
    feature.set_editor_property("primary_asset_types_to_scan", [*scans, scan])


def plan_addition(plugin_name, name):
    return dict(assets=[f"Progression/Journal/Gameplay/Notes/NDA_{plugin_name}_{name}"],
                scans=[(0, "RoNoteDataAsset")])


def draft_addition(plugin_name, name, content_id):
    path = plan_addition(plugin_name, name)["assets"][0]
    folder, asset_name = ("/" + plugin_name + "/" + path).rsplit("/", 1)
    factory = unreal.DataAssetFactory()
    factory.set_editor_property("data_asset_class", unreal.RoNoteDataAsset)
    note = unreal.AssetToolsHelpers.get_asset_tools().create_asset(asset_name, folder, unreal.RoNoteDataAsset, factory)
    if note is None:
        raise RuntimeError("Could not create " + folder + "/" + asset_name)
    note.set_editor_property("name", "Maintenance log")
    note.set_editor_property("description", "I left the spare fuse behind the third panel. Close it before the next shift.")
    note.set_editor_property("may_be_random", True)
    note.set_editor_property("pickuppable", True)
    return [note]


def populate_template(plugin_name, content_id):
    root = "/" + plugin_name
    feature = unreal.load_asset(root + "/" + plugin_name)
    path = plan_addition(plugin_name, "Note")["assets"][0]
    if not feature or unreal.EditorAssetLibrary.does_asset_exist(root + "/" + path):
        raise RuntimeError("Choose a new Game Feature for the readable note.")
    note, = draft_addition(plugin_name, "Note", content_id)
    register_collectible(feature, note, unreal.RoNoteDataAsset, "RoNoteDataAsset")
    for asset in (note, feature):
        if not unreal.EditorAssetLibrary.save_loaded_asset(asset, only_if_is_dirty=False):
            raise RuntimeError("Could not save " + asset.get_path_name())
    return {"plugin": plugin_name, "id": content_id, "assets": [note.get_path_name(), feature.get_path_name()]}
