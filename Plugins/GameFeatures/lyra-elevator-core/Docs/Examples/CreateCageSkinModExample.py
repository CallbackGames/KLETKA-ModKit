# Copyright Callback LLP. All Rights Reserved.
"""Patch the same surface on each frame without referencing game-only packages."""
from pathlib import Path
import runpy
import unreal


def visual_recipe():
    root = Path(unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_plugins_dir()))
    return runpy.run_path(str(root / "Gameplay/AtlasCosmeticsSystem/Documentation/Examples/CreateMeshVisualPatch.py"))


def frame_patches(surface):
    # Slot names are not interchangeable between the two frame meshes.
    surfaces = {
        "metal": ("WorldGridMaterial", "WorldGridMaterial"),
        "wood": ("lambert2", "lambert3"),
        "brick": ("lambert3", "lambert2"),
    }
    if surface not in surfaces:
        raise ValueError("Unknown elevator surface: " + surface)
    material = unreal.load_asset("/Engine/EngineMaterials/WorldGridMaterial")
    if not material:
        raise RuntimeError("The engine sample material is unavailable.")
    patches = []
    for mesh, slot in zip(("SM_NewElevatorFrame", "Bigger_elevator"), surfaces[surface]):
        patch = unreal.AtlasMeshVisualPatch()
        patch.set_editor_property("target_mesh", f"/ElevatorCore/World/Cage/Visuals/StaticMeshes/{mesh}.{mesh}")
        patch.set_editor_property("operation", unreal.AtlasMeshVisualOperation.MATERIAL)
        patch.set_editor_property("material_slot", slot)
        patch.set_editor_property("material", material)
        patches.append(patch)
    return patches


def draft_addition(folder, name, preset="metal"):
    return [visual_recipe()["build_definition"](folder + "/Definitions", "DA_" + name, frame_patches(preset))]


def populate_template(plugin_name, content_id, preset="metal"):
    return visual_recipe()["create_patch"](plugin_name, content_id, frame_patches(preset))
