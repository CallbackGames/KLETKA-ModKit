# Copyright Callback LLP. All Rights Reserved.
"""Create a selectable cassette with a shop offer and an optional placeable pickup."""
from pathlib import Path
import runpy

import unreal


def plan_addition(plugin_name, name, *, options=None):
    key = f"{plugin_name}_{name}" if name else plugin_name
    item = name or "ExampleCassette"
    folder = "Inventory/Upgrades/" + item + "/"
    recording = "S_" + key if name else "S_ExampleRecording"
    assets = ["Audio/Music/Cassettes/" + recording, f"Audio/Music/Radio/DA_{key}_Track", folder + "ID_" + item]
    if options is None or "Pickup" in options:
        target = folder if options is None else folder + "Pickup/"
        assets.extend([target + "B_CassettePickup", target + f"IO_{key}_PickupItem", target + f"IP_{key}_ItemPickup"])
    assets.append(folder + "DA_CassetteInventory")
    return dict(assets=assets, scans=[(1, "RoRadioTrackDataAsset")], inventory=[len(assets) - 1],
                source_files=[f"SourceArt/Audio/{recording}.wav"])


def draft_addition(plugin_name, name, content_id, *, options=None):
    root = "/" + plugin_name + "/"
    paths = plan_addition(plugin_name, name, options=options)["assets"]
    folder = root + paths[2].rsplit("/", 1)[0]
    tools = unreal.AssetToolsHelpers.get_asset_tools()
    assets = []

    def create(name, destination, cls):
        factory = unreal.DataAssetFactory()
        factory.set_editor_property("data_asset_class", cls)
        obj = tools.create_asset(name, destination, cls, factory)
        if obj is None:
            raise RuntimeError("Could not create " + destination + "/" + name)
        assets.append(obj)
        return obj

    create_recording = runpy.run_path(str(Path(__file__).with_name("ModKitSampleAudio.py")))["create_recording"]
    audio, filename = paths[0].rsplit("/", 1)
    recording = create_recording(root + audio, plugin_name, tools, filename)
    if recording is None:
        raise RuntimeError("The example recording could not be imported as a Sound Wave.")
    assets.append(recording)
    radio, track_name = paths[1].rsplit("/", 1)
    track = create(track_name, root + radio, unreal.RoRadioTrackDataAsset)
    track.set_editor_property("author_display_name", plugin_name)
    track.set_editor_property("track_display_name", "Three tones")
    track.set_editor_property("sound", recording)
    item = create(paths[2].rsplit("/", 1)[1], folder, unreal.AtlasInventoryItemDefinition)
    item.set_editor_property("display_name", "Three tones cassette")
    item.set_editor_property("description", "Insert this cassette into the elevator's tape deck.")
    tags = unreal.GameplayTagContainer()
    if (not tags.import_text('(GameplayTags=((TagName="Inventory.Item.Gameplay.Family.Cassette")))')
            or unreal.GameplayTagLibrary.get_num_gameplay_tags_in_container(tags) != 1):
        raise RuntimeError("The tape deck's cassette family tag is unavailable.")
    item.set_editor_property("gameplay_tags", tags)
    exact = unreal.new_object(unreal.InventoryFragment_TapeDeckCassette, outer=item)
    exact.set_editor_property("exact_track_asset", track)
    presentation = unreal.new_object(unreal.InventoryFragment_WorldActor, outer=item)
    presentation.set_editor_property("static_mesh", unreal.load_asset("/Engine/BasicShapes/Cube"))
    presentation.set_editor_property("pickup_display_name", "Three tones cassette")
    item.set_editor_property("fragments", [exact, presentation])

    if options is None or "Pickup" in options:
        target = root + paths[3].rsplit("/", 1)[0]
        bp_factory = unreal.BlueprintFactory()
        bp_factory.set_editor_property("parent_class", unreal.AtlasInteractiveWorldCollectable)
        pickup = tools.create_asset("B_CassettePickup", target, unreal.Blueprint, bp_factory)
        if pickup is None:
            raise RuntimeError("Could not create the cassette pickup.")
        plugins = Path(unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_plugins_dir()))
        inventory_recipe = runpy.run_path(str(plugins / "Gameplay/AtlasInventorySystem/Docs/Examples/CreateInventoryModExample.py"))
        key = f"{plugin_name}_{name}" if name else plugin_name
        assets.append(pickup)
        assets.extend(inventory_recipe["configure_pickup"](pickup, key, target, item, label="Pick up cassette"))

    content = create("DA_CassetteInventory", folder, unreal.AtlasInventoryContentSet)
    content.set_editor_property("content_id", content_id + ".inventory")
    content.set_editor_property("items", [item])
    return assets


def addition_actions(feature, assets, content_id):
    item = assets[2]
    shop = unreal.new_object(unreal.LeGameFeatureAction_AddShopContent, outer=feature)
    assortment = unreal.PrimaryAssetId()
    if not assortment.import_text("ShopAssortment:kletka.shop.default"):
        raise RuntimeError("The default shop assortment is unavailable.")
    shop.set_editor_property("target_assortment", assortment)
    offer = unreal.LeShopOffer()
    offer.set_editor_property("offer_id", content_id + ".cassette")
    offer.set_editor_property("item", item)
    offer.set_editor_property("weight", 1.0)
    change = unreal.LeShopOfferChange()
    change.set_editor_property("offer", offer)
    shop.set_editor_property("changes", [change])
    return [shop]


def populate_template(plugin_name, content_id, *, options=None):
    root = "/" + plugin_name
    feature = unreal.load_asset(root + "/" + plugin_name)
    if not feature or any(unreal.EditorAssetLibrary.does_asset_exist(root + "/" + path)
                          for path in plan_addition(plugin_name, "", options=options)["assets"]):
        raise RuntimeError("Choose a new Game Feature for the cassette.")
    assets = draft_addition(plugin_name, "", content_id, options=options)
    shared = runpy.run_path(str(Path(__file__).with_name("CreateReadableNoteExample.py")))
    shared["register_collectible"](feature, assets[1], unreal.RoRadioTrackDataAsset, "RoRadioTrackDataAsset")
    inventory = unreal.new_object(unreal.AtlasGameFeatureAction_AddInventoryContent, outer=feature)
    inventory.set_editor_property("content", assets[-1])
    feature.set_editor_property("actions", [*feature.get_editor_property("actions"), inventory,
                                            *addition_actions(feature, assets, content_id)])
    for asset in [*assets, feature]:
        if not unreal.EditorAssetLibrary.save_loaded_asset(asset, only_if_is_dirty=False):
            raise RuntimeError("Could not save " + asset.get_path_name())
    return {"plugin": plugin_name, "id": content_id, "assets": [a.get_path_name() for a in [*assets, feature]]}
