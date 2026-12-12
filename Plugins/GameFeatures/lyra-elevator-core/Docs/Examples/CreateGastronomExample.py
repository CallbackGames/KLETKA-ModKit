# Copyright Callback LLP. All Rights Reserved.
"""Add a small Endless floor requiring the real bundled Gastronom descriptor."""
import json
from pathlib import Path
import runpy
import unreal


def create():
    project = Path(unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir())).resolve()
    workflow = runpy.run_path(str(project / "Tools/ContentModWorkflow.py"))
    requirement = "kletka.dlc.gastronom"
    sources = workflow["dependency_sources"](project)
    path, data, bundled = workflow["resolve_dependency"](sources, requirement, "", requirement)
    if not bundled or data["package"].get("entitlementType") != "PlatformDLC":
        raise RuntimeError(f"Expected bundled Gastronom DLC in {path}")
    # Rehearse a missing catalog in memory. Never change the installed DLC or account.
    filtered = {key: entries for key, entries in sources[0].items() if key != requirement}
    try:
        workflow["resolve_dependency"]((filtered, []), requirement, "", requirement)
    except ValueError as exc:
        unreal.log("Expected missing-DLC diagnostic: " + str(exc))
    else:
        raise RuntimeError("The missing DLC was not detected.")
    name = "AtlasGastronomFloor"
    root = project / "Plugins/GameFeatures" / name
    if root.exists():
        raise ValueError(f"{root} already exists. Open that example in the Wizard instead.")
    floor = runpy.run_path(str(Path(__file__).with_name("CreateFloorModExample.py")))
    floor["create_example"](name, "example.gastronom.floor")
    manifest = root / "ams_manifest.json"
    values = json.loads(manifest.read_text(encoding="utf-8-sig"))
    dependencies = values["package"].setdefault("dependencies", [])
    if requirement not in dependencies:
        dependencies.append(requirement)
    values["profile"]["displayName"] = "Example floor requiring Gastronom"
    values["profile"]["card"]["tags"] = ["Floors"]
    temp = manifest.with_suffix(".json.tmp")
    with temp.open("x", encoding="utf-8") as file:
        json.dump(values, file, ensure_ascii=False, indent=2)
    temp.replace(manifest)
    unreal.log(f"Created {name}. Check Release Summary. Guest policy: " + data["package"]["joinEntitlementPolicy"])
    return manifest


if __name__ == "__main__":
    create()
