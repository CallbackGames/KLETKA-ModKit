# Copyright Callback LLP. All Rights Reserved.
"""Add an editable supermarket aisle to Endless, gated by the bundled Gastronom descriptor.

The shelves, produce and checkout are a blockout built with local engine shapes.
Replace them with your own art. No game mesh packages are copied into the mod.
"""
import json
from pathlib import Path
import runpy
import unreal


def market_layout():
    cube = unreal.load_asset("/Engine/BasicShapes/Cube")
    sphere = unreal.load_asset("/Engine/BasicShapes/Sphere")
    if not cube or not sphere:
        raise RuntimeError("The starter map needs the Unreal basic cube and sphere.")
    meshes, transforms = [], []

    def place(mesh, x, y, z, width, depth, height):
        meshes.append(mesh)
        transforms.append(unreal.Transform(location=unreal.Vector(x, y, z),
                                          scale=unreal.Vector(width / 100, depth / 100, height / 100)))

    # Keep the entrance at the origin and the central path clear for navigation.
    for side in (-1, 1):
        for x in (750, 1250):
            y = side * 250
            place(cube, x, y + side * 37, 100, 440, 6, 200)
            for dx in (-217, 217):
                place(cube, x + dx, y, 100, 6, 80, 200)
            for z in (12, 72, 132, 192):
                place(cube, x, y, z, 428, 80, 6)
            for dx in (-140, -90, -40):
                place(sphere, x + dx, y, 91, 32, 32, 32)
    # Checkout counter, register and overhead sign.
    place(cube, 1880, 170, 45, 130, 300, 90)
    place(cube, 1880, 95, 105, 75, 65, 30)
    place(cube, 1880, 295, 175, 8, 8, 170)
    place(cube, 1880, 195, 260, 12, 210, 55)

    def create_map(path, layout):
        return unreal.LeFloorModAuthoringLibrary.create_furnished_example_floor_map(path, layout, meshes, transforms)

    return create_map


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
    floor["create_example"](name, "example.gastronom.floor", create_map=market_layout())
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
