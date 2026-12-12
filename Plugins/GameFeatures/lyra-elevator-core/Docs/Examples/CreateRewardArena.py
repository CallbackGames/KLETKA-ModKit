# Copyright Callback LLP. All Rights Reserved.
"""Local authoring example. The boss recipe owns the floor, objective and trophy."""
import json
from pathlib import Path
import unreal


def create():
    project = Path(unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir())).resolve()
    plugins = project / "Plugins/GameFeatures"
    name = "AtlasRewardArena"
    root = plugins / name
    if root.exists():
        raise ValueError(f"{root} already exists. Open that example in the Wizard instead.")
    library = json.loads((plugins / "AtlasInventoryExample/ams_manifest.json").read_text(encoding="utf-8-sig"))
    requirement = library["contentId"] + "@" + library["release"]["version"]
    identity = unreal.AMSModAuthoringIdentity()
    identity.set_editor_property("template", unreal.AMSModTemplate.GAMEPLAY_GAME_FEATURE)
    identity.set_editor_property("template_id", "ElevatorCore.Boss")
    identity.set_editor_property("plugin_name", name)
    identity.set_editor_property("content_id", "example.reward.arena")
    request = unreal.AMSNewModRequest()
    request.set_editor_property("identity", identity)
    created = unreal.AMSModAuthoringBlueprintLibrary.create_mod_from_template(request)
    if not created or not created.get_editor_property("success"):
        raise RuntimeError("Arena creation failed. Check the authoring log.")
    path = Path(created.get_editor_property("mod_root")).resolve() / "ams_manifest.json"
    if path != root / "ams_manifest.json":
        raise RuntimeError("Unexpected output directory: " + str(path))
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    # This is a versioned runtime dependency, with no asset imports from the other mod.
    dependencies = data["package"].setdefault("dependencies", [])
    if requirement not in dependencies:
        dependencies.append(requirement)
    data["profile"]["displayName"] = "Example reward arena"
    data["profile"]["card"]["tags"] = ["Floors", "Enemies"]
    temp = path.with_suffix(".json.tmp")
    with temp.open("x", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=False, indent=2)
    temp.replace(path)
    unreal.log(f"Created {name}. Cook {requirement} first, then cook the arena for the same platform.")
    return path


if __name__ == "__main__":
    create()
