# Copyright Callback LLP. All Rights Reserved.
"""KLETKA item starter with a mod-owned blendable material on both craftable items."""
from pathlib import Path
import runpy

import unreal


def add_mesh(actor, name, parent_name, mesh, material):
    subsystem = unreal.get_engine_subsystem(unreal.SubobjectDataSubsystem)
    lib = unreal.SubobjectDataBlueprintFunctionLibrary
    handles = subsystem.k2_gather_subobject_data_for_blueprint(actor)
    parent = handles[0]
    if parent_name:
        parent = next(h for h in handles if lib.get_object_for_blueprint(lib.get_data(h), actor)
                      and lib.get_object_for_blueprint(lib.get_data(h), actor).get_name() == parent_name)
    handle, failure = subsystem.add_new_subobject(unreal.AddNewSubobjectParams(
        parent_handle=parent, new_class=unreal.StaticMeshComponent, blueprint_context=actor))
    if str(failure):
        raise RuntimeError(str(failure))
    subsystem.rename_subobject(handle, name)
    component = lib.get_object_for_blueprint(lib.get_data(handle), actor)
    component.set_static_mesh(mesh)
    component.set_material(0, material)
    component.set_editor_property("relative_scale3d", unreal.Vector(0.18, 0.10, 0.10))
    component.set_collision_profile_name("NoCollision" if parent_name else "BlockAllDynamic")


def inventory_owner():
    plugins = Path(unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_plugins_dir()))
    return runpy.run_path(str(plugins / "Gameplay/AtlasInventorySystem/Docs/Examples/CreateInventoryModExample.py"))


def plan_addition(plugin_name, name):
    plan = inventory_owner()["plan_addition"](plugin_name, name)
    folder = "Inventory/Crafting/" + name + "/"
    plan["assets"].extend(folder + asset for asset in ("MI_Item", "B_HeldItem", "DA_ItemEquipment"))
    return plan


def draft_addition(plugin_name, name, content_id, *, catalog_firearm=False):
    return build_item(plugin_name, name, content_id, catalog_firearm)


def populate_template(plugin_name, content_id, *, catalog_firearm=False):
    return build_item(plugin_name, "", content_id, catalog_firearm)


def build_item(plugin_name, addition_name, content_id, catalog_firearm):
    owner = inventory_owner()
    parent = unreal.load_asset("/ElevatorCore/ModKit/Presentation/Materials/Item/MI_ModItem")
    mesh = unreal.load_asset("/Engine/BasicShapes/Cube")
    if not parent or not mesh:
        raise RuntimeError("Missing the public item material or the engine starter mesh.")
    folder = "/" + plugin_name + "/Inventory/Crafting/" + (addition_name or "ExampleItem")
    if unreal.EditorAssetLibrary.does_asset_exist(folder + "/MI_Item"):
        raise RuntimeError("MI_Item already exists.")
    if addition_name:
        inventory = owner["draft_addition"](plugin_name, addition_name, content_id)
    else:
        result = owner["populate_template"](plugin_name, content_id)
    material = unreal.AssetToolsHelpers.get_asset_tools().create_asset(
        "MI_Item", folder, unreal.MaterialInstanceConstant, unreal.MaterialInstanceConstantFactoryNew())
    if not material:
        raise RuntimeError("Could not create the item's material instance.")
    unreal.MaterialEditingLibrary.set_material_instance_parent(material, parent)
    assets = [material]
    tools = unreal.AssetToolsHelpers.get_asset_tools()
    def data_asset(name, cls):
        factory = unreal.DataAssetFactory()
        factory.set_editor_property("data_asset_class", cls)
        asset = tools.create_asset(name, folder, cls, factory)
        if not asset:
            raise RuntimeError("Could not create " + name)
        assets.append(asset)
        return asset

    factory = unreal.BlueprintFactory()
    factory.set_editor_property("parent_class", unreal.AtlasEquipmentActor)
    held = tools.create_asset("B_HeldItem", folder, unreal.Blueprint, factory)
    if not held:
        raise RuntimeError("Could not create the equipment visual.")
    for role in ("WorldView", "FirstPersonView"):
        add_mesh(held, "Item" + role, role, mesh, material)
    if not unreal.BlueprintEditorLibrary.compile_blueprint(held):
        raise RuntimeError("Could not compile the equipment visual.")
    assets.append(held)
    equipment = data_asset("DA_ItemEquipment", unreal.AtlasEquipmentDefinition)
    hosts = unreal.GameplayTagContainer()
    if not hosts.import_text('(GameplayTags=((TagName="Equipment.Capability.Host.Hands")))'):
        raise RuntimeError("The public hands equipment capability is unavailable.")
    equipment.set_editor_property("host_capabilities", hosts)
    rule = unreal.AtlasEquipmentActorToSpawn()
    rule.set_editor_property("actor_class", held.generated_class())
    rule.set_editor_property("attachment_source", unreal.AtlasEquipmentAttachmentSource.SPAWN_RULE)
    rule.set_editor_property("attachment_role", "MainHand")
    equipment.set_editor_property("spawn_actor_rules", [rule])
    for name in ("DA_Ingredient", "DA_ExampleItem"):
        item = unreal.load_asset(folder + "/" + name)
        fragments = list(item.get_editor_property("fragments"))
        visual = next((f for f in fragments if isinstance(f, unreal.InventoryFragment_WorldActor)), None)
        if visual is None:
            visual = unreal.new_object(unreal.InventoryFragment_WorldActor, outer=item)
            item.set_editor_property("fragments", [*fragments, visual])
        visual.set_editor_property("static_mesh", mesh)
        visual.set_editor_property("material_overrides", [material])
        if name == "DA_ExampleItem":
            if catalog_firearm:
                ammo = unreal.PrimaryAssetId()
                if not ammo.import_text('InventoryItem:item_405F01E94523CC28DEAAA5A00AAF8BB7'):
                    raise RuntimeError('Could not read the Boltspitter ammunition ID.')
                if not unreal.AtlasEquipmentKitFactory.configure_catalog_firearm(item, equipment, ammo, 'Rifle'):
                    raise RuntimeError('Could not create the mod rifle and its host animation bindings.')
            equippable = unreal.new_object(unreal.InventoryFragment_Equippable, outer=item)
            equippable.set_editor_property("equipment_definition", equipment)
            item.set_editor_property("fragments", [*item.get_editor_property("fragments"), equippable])
        assets.append(item)
    pickup = unreal.load_asset(folder + "/B_IngredientPickup")
    sub = unreal.get_engine_subsystem(unreal.SubobjectDataSubsystem)
    lib = unreal.SubobjectDataBlueprintFunctionLibrary
    meshes = [lib.get_object_for_blueprint(lib.get_data(h), pickup) for h in sub.k2_gather_subobject_data_for_blueprint(pickup)]
    pickup_mesh = next(c for c in meshes if isinstance(c, unreal.StaticMeshComponent) and c.get_name().startswith("PickupMesh"))
    pickup_mesh.set_material(0, material)
    assets.append(pickup)
    if addition_name:
        return [*inventory, material, held, equipment]
    for asset in assets:
        if not unreal.EditorAssetLibrary.save_loaded_asset(asset, only_if_is_dirty=False):
            raise RuntimeError("Could not save " + asset.get_path_name())
    result["assets"] = list(dict.fromkeys([*result["assets"], *(asset.get_path_name() for asset in assets)]))
    return result

