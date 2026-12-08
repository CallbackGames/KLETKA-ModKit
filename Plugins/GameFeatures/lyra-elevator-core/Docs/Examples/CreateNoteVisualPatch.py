# Copyright Callback LLP. All Rights Reserved.
from pathlib import Path
import runpy
import unreal


def populate_template(plugin_name, content_id):
    root = Path(unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_plugins_dir()))
    create = runpy.run_path(str(root / "Gameplay/AtlasCosmeticsSystem/Documentation/Examples/CreateMeshVisualPatch.py"))["create_patch"]
    base = "/ElevatorCore/World/Environment/Notes/Visuals/"
    patches = []
    placeholder = unreal.load_asset("/Engine/EngineResources/DefaultTexture")
    if not placeholder:
        raise RuntimeError("Missing engine sample texture.")
    for mesh, texture in (("Paper_00", "T_Paper_02"), ("SM_Clipboard", "Patient_Sheet_diffuse_normal_256x256_P48")):
        patch = unreal.AtlasMeshVisualPatch()
        patch.set_editor_property("target_mesh", f"{base}StaticMeshes/{mesh}.{mesh}")
        patch.set_editor_property("original_texture", f"{base}Textures/{texture}.{texture}")
        patch.set_editor_property("texture", placeholder)
        patches.append(patch)
    return create(plugin_name, content_id, patches)
