# Copyright Callback LLP. All Rights Reserved.
"""KLETKA inventory item with optional presentation, equipment, pickup, crafting and shop contributions."""
from pathlib import Path
import runpy

import unreal


def add_mesh(actor, name, parent_name, mesh, material, *, shared=False, scale=None):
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
    if shared:
        component.set_editor_property("component_tags", ["Atlas.ItemVisual"])
    component.set_static_mesh(mesh)
    if material:
        component.set_material(0, material)
    component.set_editor_property("relative_scale3d", scale or unreal.Vector(0.18, 0.10, 0.10))
    component.set_collision_profile_name("NoCollision" if parent_name else "BlockAllDynamic")


def inventory_owner():
    plugins = Path(unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_plugins_dir()))
    return runpy.run_path(str(plugins / "Gameplay/AtlasInventorySystem/Docs/Examples/CreateInventoryModExample.py"))


def plan_addition(plugin_name, name, *, options=None, catalog_firearm=False):
    if options is not None:
        supported = {"Visuals", "Crafting", "Workbench", "Pickup", "Shop"}
        if not catalog_firearm:
            supported.update({"Equippable", "Throwable"})
        unknown = set(options) - supported
        if unknown:
            raise ValueError("Unsupported item options: " + ", ".join(sorted(unknown)))
        plan = inventory_owner()["starter_plan"](plugin_name, name, options, local_ingredient=False)
        root = plan["assets"][0].rsplit("/", 1)[0]
        if "Visuals" in options:
            plan["assets"].append(root + "/Visuals/MI_Item")
        if catalog_firearm or "Equippable" in options or "Throwable" in options:
            plan["assets"].extend([root + "/Equipment/B_HeldItem", root + "/Equipment/DA_ItemEquipment"])
        if catalog_firearm:
            plan["primary_asset"] = f"/{plugin_name}/{root}/Equipment/DA_ItemEquipment.DA_ItemEquipment"
        if "Throwable" in options:
            plan["assets"].append(root + "/Throwing/B_ThrownItem")
        return plan
    plan = inventory_owner()["plan_addition"](plugin_name, name)
    folder = "Inventory/Crafting/" + (name or "ExampleItem") + "/"
    plan["assets"].extend(folder + asset for asset in ("MI_Item", "B_HeldItem", "DA_ItemEquipment"))
    return plan


def draft_addition(plugin_name, name, content_id, *, catalog_firearm=False, options=None):
    if options is not None:
        plan = plan_addition(plugin_name, name, options=options, catalog_firearm=catalog_firearm)
        return draft_item(plugin_name, name, content_id, plan, options, catalog_firearm)
    return build_item(plugin_name, name, content_id, catalog_firearm)


def addition_actions(feature, assets, content_id, *, options=None):
    if not options or "Shop" not in options:
        return []
    shop = runpy.run_path(str(Path(__file__).with_name("CreateShopModExample.py")))
    return shop["addition_actions"](feature, assets, content_id)


def populate_template(plugin_name, content_id, *, catalog_firearm=False, options=None):
    if options is not None:
        plan = plan_addition(plugin_name, "", options=options, catalog_firearm=catalog_firearm)
        return inventory_owner()["populate_starter"](
            plugin_name, content_id, plan, lambda: draft_item(plugin_name, "", content_id, plan, options, catalog_firearm),
            lambda feature, assets, namespace: addition_actions(feature, assets, namespace, options=options))
    return build_item(plugin_name, "", content_id, catalog_firearm)


def create_material(folder, parent):
    material = unreal.AssetToolsHelpers.get_asset_tools().create_asset(
        "MI_Item", folder, unreal.MaterialInstanceConstant, unreal.MaterialInstanceConstantFactoryNew())
    if not material:
        raise RuntimeError("Could not create the item's material instance.")
    unreal.MaterialEditingLibrary.set_material_instance_parent(material, parent)
    return material


def create_equipment(folder, mesh, material, *, source=None, scale=None):
    tools = unreal.AssetToolsHelpers.get_asset_tools()
    factory = unreal.BlueprintFactory()
    factory.set_editor_property("parent_class", unreal.AtlasEquipmentActor)
    held = tools.create_asset("B_HeldItem", folder, unreal.Blueprint, factory)
    if not held:
        raise RuntimeError("Could not create the equipment visual.")
    for role in ("WorldView", "FirstPersonView"):
        add_mesh(held, "Item" + role, role, mesh, material, shared=source is not None, scale=scale)
    if source is not None:
        subsystem = unreal.get_engine_subsystem(unreal.SubobjectDataSubsystem)
        root = subsystem.k2_gather_subobject_data_for_blueprint(held)[0]
        _, error = subsystem.add_new_subobject(unreal.AddNewSubobjectParams(
            parent_handle=root, new_class=unreal.AtlasFirstPersonItemComponent, blueprint_context=held))
        if str(error):
            raise RuntimeError(f"Unable to create first-person placement: {error}")
    if not unreal.BlueprintEditorLibrary.compile_blueprint(held):
        raise RuntimeError("Could not compile the equipment visual.")
    factory = unreal.DataAssetFactory()
    factory.set_editor_property("data_asset_class", unreal.AtlasEquipmentDefinition)
    equipment = tools.create_asset("DA_ItemEquipment", folder, unreal.AtlasEquipmentDefinition, factory)
    if not equipment:
        raise RuntimeError("Could not create the equipment definition.")
    hosts = unreal.GameplayTagContainer()
    if not hosts.import_text('(GameplayTags=((TagName="Equipment.Capability.Host.Hands")))'):
        raise RuntimeError("The public hands equipment capability is unavailable.")
    equipment.set_editor_property("host_capabilities", hosts)
    if source is not None:
        equipment.set_editor_property("item_visual_source", source)
    rule = unreal.AtlasEquipmentActorToSpawn()
    rule.set_editor_property("actor_class", held.generated_class())
    rule.set_editor_property("attachment_source", unreal.AtlasEquipmentAttachmentSource.SPAWN_RULE)
    rule.set_editor_property("attachment_role", "MainHand")
    equipment.set_editor_property("spawn_actor_rules", [rule])
    return held, equipment


def equip_item(item, equipment, catalog_firearm, ammo_id=None):
    if catalog_firearm:
        ammo = unreal.PrimaryAssetId()
        if not ammo.import_text(ammo_id or "InventoryItem:item_405F01E94523CC28DEAAA5A00AAF8BB7"):
            raise RuntimeError('Could not read the published ammunition ID.')
        if not unreal.AtlasEquipmentKitFactory.configure_catalog_firearm(item, equipment, ammo, 'Rifle'):
            raise RuntimeError('Could not create the mod rifle and its host animation bindings.')
    equippable = unreal.new_object(unreal.InventoryFragment_Equippable, outer=item)
    equippable.set_editor_property("equipment_definition", equipment)
    item.set_editor_property("fragments", [*item.get_editor_property("fragments"), equippable])


def set_pickup_material(pickup, material, *, shared=False, model=None):
    sub = unreal.get_engine_subsystem(unreal.SubobjectDataSubsystem)
    lib = unreal.SubobjectDataBlueprintFunctionLibrary
    meshes = [lib.get_object_for_blueprint(lib.get_data(h), pickup) for h in sub.k2_gather_subobject_data_for_blueprint(pickup)]
    pickup_mesh = next(c for c in meshes if isinstance(c, unreal.StaticMeshComponent) and c.get_name().startswith("PickupMesh"))
    if model:
        pickup_mesh.set_static_mesh(model)
    if shared:
        # The item owns import scale. Avoid applying the placeholder scale a second time.
        pickup_mesh.set_editor_property("relative_scale3d", unreal.Vector(1, 1, 1))
        # A placed pickup stays on its authored anchor. A simulated child would detach from
        # it and stop following the ground offset. This does not affect runtime drops.
        unreal.get_default_object(pickup.generated_class()).set_editor_property("simulate_physics", False)
    if material:
        pickup_mesh.set_material(0, material)
    # Rebuild the generated class's defaults copy list before the very first spawn.
    # Saving the CDO alone only refreshes that list after reopening the package.
    if (shared or model) and not unreal.BlueprintEditorLibrary.compile_blueprint(pickup):
        raise RuntimeError("Could not compile the placed pickup with shared item visuals.")


def draft_item(plugin_name, name, content_id, plan, options, catalog_firearm, *, model=None, ammo_id=None):
    mesh = model or unreal.load_asset("/Engine/BasicShapes/Cube")
    parent = unreal.load_asset("/ElevatorCore/ModKit/Presentation/Materials/Item/MI_ModItem") if "Visuals" in options else None
    if not mesh or ("Visuals" in options and not parent):
        raise RuntimeError("Missing the requested item material or the engine starter mesh.")
    if "Throwable" in options:
        # Reflected name of the native AtlasProjectileBase actor (the leading A is the actor prefix).
        projectile = unreal.load_class(None, "/Script/AtlasCombat.tlasProjectileBase")
        if not projectile or not hasattr(unreal.AtlasEquipmentKitFactory, "configure_throwable"):
            raise RuntimeError("Throwable requires an updated ModKit with the combat projectile authoring tools.")
    scrap = None
    if "Crafting" in options or "Workbench" in options:
        scrap = unreal.PrimaryAssetId()
        if not scrap.import_text("InventoryItem:item_CAD71364492DD50EC41C3FB3B28624FD"):
            raise RuntimeError("Could not read the published Scrap ID.")
    assets = inventory_owner()["draft_starter"](plugin_name, name, content_id, plan, catalog_ingredient=scrap)
    folder = "/" + plugin_name + "/" + plan["assets"][0].rsplit("/", 1)[0]
    item = assets[0]
    visual = next(f for f in item.get_editor_property("fragments") if isinstance(f, unreal.InventoryFragment_WorldActor))
    scale = unreal.Vector(1, 1, 1) if model else None
    if model:
        visual.set_editor_property("static_mesh", model)
        visual.set_editor_property("use_shared_item_visuals", True)
    equips = catalog_firearm or "Equippable" in options or "Throwable" in options
    material = None
    if parent:
        material = create_material(folder + "/Visuals", parent)
        assets.append(material)
        visual.set_editor_property("material_overrides", [material])
    if "Pickup" in options and (equips or material or model):
        set_pickup_material(next(a for a in assets if a.get_name() == "B_ItemPickup"), material, shared=equips or bool(model), model=model)
    if equips:
        visual.set_editor_property("use_shared_item_visuals", True)
        if not model:
            visual.set_editor_property("mesh_scales", {mesh: unreal.Vector(0.18, 0.10, 0.10)})
        grips = runpy.run_path(str(Path(__file__).with_name("ItemGripPresets.py")))
        style = grips["apply_grip_presets"](visual, "Throwable" in options, catalog_firearm)
        held, equipment = create_equipment(folder + "/Equipment", mesh, material, source=item, scale=scale)
        equipment.set_editor_property("presentation_style", style)
        assets.extend([held, equipment])
        equip_item(item, equipment, catalog_firearm, ammo_id)
        if "Throwable" in options:
            factory = unreal.BlueprintFactory()
            factory.set_editor_property("parent_class", projectile)
            thrown = unreal.AssetToolsHelpers.get_asset_tools().create_asset(
                "B_ThrownItem", folder + "/Throwing", unreal.Blueprint, factory)
            if not thrown:
                raise RuntimeError("Could not create the thrown projectile.")
            add_mesh(thrown, "ItemMesh", "Collision", mesh, material, shared=True, scale=scale)
            if not unreal.BlueprintEditorLibrary.compile_blueprint(thrown):
                raise RuntimeError("Could not compile the thrown projectile.")
            if not unreal.AtlasEquipmentKitFactory.configure_throwable(equipment, thrown.generated_class()):
                raise RuntimeError("Could not bind the projectile to a stack-powered throw action.")
            assets.append(thrown)
    return assets


def build_item(plugin_name, addition_name, content_id, catalog_firearm):
    """Keep the original complete sample for scripts that omit the new options argument."""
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
    material = create_material(folder, parent)
    held, equipment = create_equipment(folder, mesh, material)
    assets = [material, held, equipment]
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
            equip_item(item, equipment, catalog_firearm)
        assets.append(item)
    pickup = unreal.load_asset(folder + "/B_IngredientPickup")
    set_pickup_material(pickup, material)
    assets.append(pickup)
    if addition_name:
        return [*inventory, material, held, equipment]
    for asset in assets:
        if not unreal.EditorAssetLibrary.save_loaded_asset(asset, only_if_is_dirty=False):
            raise RuntimeError("Could not save " + asset.get_path_name())
    result["assets"] = list(dict.fromkeys([*result["assets"], *(asset.get_path_name() for asset in assets)]))
    return result

