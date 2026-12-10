# Copyright Callback LLP. All Rights Reserved.
"""KLETKA body starter using the public wardrobe action, mesh and material contract."""
from pathlib import Path
import runpy

import unreal


def body_recipe():
    plugins = Path(unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_plugins_dir()))
    owner = runpy.run_path(str(plugins / "Gameplay/AtlasCosmeticsSystem/Documentation/Examples/CreateCosmeticModExample.py"))
    body = "/ElevatorCore/Characters/Cosmetics/Hero_00/Visuals/Skeletal/SKMP_Hero_00_Body"
    meshes = [unreal.load_asset(body + suffix) for suffix in ("", "_FP")]
    if not all(meshes):
        raise RuntimeError("Missing KLETKA public body meshes. Check the SDK distribution.")

    def add_body(actor, folder):
        first_person_view = unreal.get_default_object(actor.generated_class()).get_first_person_view()
        first_person_view.set_editor_property("bFollowOwningCamera", True)
        # Match the stock outfit's camera-relative origin for SKMP_Hero_00_Body_FP.
        first_person_view.set_editor_property("relative_location", unreal.Vector(0, 0, -170))
        first_person_view.set_editor_property("relative_rotation", unreal.Rotator(yaw=-90))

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
        return []

    return owner, add_body


def draft_addition(folder, name):
    owner, geometry = body_recipe()
    return owner["build_cosmetic"](folder, ("B_" + name, "DA_" + name), ("AccountEconomy.Equipment.Slot.Body",),
                                   geometry, name, "Body outfit with world and first-person meshes.")


def populate_template(plugin_name, content_id):
    owner, add_body = body_recipe()
    return owner["create_cosmetic_assets"](
        plugin_name, content_id, ("AccountEconomy.Equipment.Slot.Body",), add_body,
        "Example outfit", "Body outfit with world and first-person meshes.")

