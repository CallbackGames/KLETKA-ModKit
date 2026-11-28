# Copyright Callback LLP. All Rights Reserved.
"""KLETKA body starter using the public wardrobe action, mesh and material contract."""
from pathlib import Path
import runpy

import unreal


def populate_template(plugin_name, content_id):
    plugins = Path(unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_plugins_dir()))
    owner = runpy.run_path(str(plugins / "Gameplay/AtlasCosmeticsSystem/Documentation/Examples/CreateCosmeticModExample.py"))
    base = "/ElevatorCore/ModKit/Presentation/"
    meshes = [unreal.load_asset(base + "Body/SKM_ModBody" + suffix) for suffix in ("", "_FP")]
    parent = unreal.load_asset(base + "Materials/Character/MI_ModCharacter")
    if not parent or not all(meshes):
        raise RuntimeError("Missing KLETKA public body or character material. Check the SDK distribution.")

    def add_body(actor, folder):
        tools = unreal.AssetToolsHelpers.get_asset_tools()
        material = tools.create_asset("MI_Outfit", folder, unreal.MaterialInstanceConstant,
                                      unreal.MaterialInstanceConstantFactoryNew())
        if not material:
            raise RuntimeError("MI_Outfit already exists or could not be created.")
        unreal.MaterialEditingLibrary.set_material_instance_parent(material, parent)
        sub = unreal.get_engine_subsystem(unreal.SubobjectDataSubsystem)
        lib = unreal.SubobjectDataBlueprintFunctionLibrary
        handles = sub.k2_gather_subobject_data_for_blueprint(actor)
        for role, mesh in zip(("WorldView", "FirstPersonView"), meshes):
            root = next((h for h in handles if lib.get_object_for_blueprint(lib.get_data(h), actor)
                         and lib.get_object_for_blueprint(lib.get_data(h), actor).get_name() == role), None)
            if root is None:
                raise RuntimeError("Missing inherited " + role)
            handle, error = sub.add_new_subobject(unreal.AddNewSubobjectParams(
                parent_handle=root, new_class=unreal.AtlasCosmeticBodyMeshComponent, blueprint_context=actor))
            if str(error):
                raise RuntimeError(str(error))
            sub.rename_subobject(handle, "Outfit" + role)
            component = lib.get_object_for_blueprint(lib.get_data(handle), actor)
            component.set_skeletal_mesh_asset(mesh)
            component.set_collision_enabled(unreal.CollisionEnabled.NO_COLLISION)
            for slot in range(component.get_num_materials()):
                component.set_material(slot, material)
        return [material]

    return owner["create_cosmetic_assets"](
        plugin_name, content_id, ("AccountEconomy.Equipment.Slot.Body",), add_body,
        "Example outfit", "Body outfit with world and first-person meshes.")

