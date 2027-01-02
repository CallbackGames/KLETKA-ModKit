"""Run from Unreal Python in an open KLETKA ModKit. Creates no project assets."""
import json
import runpy
from pathlib import Path

import unreal


def check_door():
    root = Path(unreal.Paths.project_dir()).resolve()
    recipe = root / "Plugins/Framework/AtlasLuaFramework/Docs/Examples/CreateLuaDoorExample.py"
    script = unreal.new_object(unreal.AtlasLuaScript)
    script.set_editor_property("api_version", 2)
    script.set_editor_property("source_code", runpy.run_path(str(recipe))["SOURCE"])

    preview = unreal.new_object(unreal.load_class(None, "/Script/AtlasLuaFrameworkEditor.AtlasLuaEventPreview"))
    read = preview.get_editor_property
    tag = unreal.GameplayTag()
    if not tag.import_text('(TagName="Interaction.Focus")'):
        raise RuntimeError("The ModKit must provide the Interaction.Focus tag.")
    preview.set_editor_property("event", tag)

    def run(state, opened):
        flag = unreal.AtlasVariantValue()
        flag.set_editor_property("value_type", unreal.AtlasVariantValueType.BOOL)
        flag.set_editor_property("bool_value", opened)
        preview.set_editor_property("context", {tag: flag})
        preview.set_editor_property("starting_state", state)
        return preview.call_method("RunTestEvent", (script,))

    state = "{}"
    for count, opened, expected in ((1, False, 1), (2, True, 0)):
        if not run(state, opened):
            raise RuntimeError(read("error"))
        state = read("next_state")
        observed = [(s.channel.export_text(), s.number, s.text) for s in read("signals")]
        if json.loads(state) != {"activations": count} or observed != [(tag.export_text(), expected, "")]:
            raise RuntimeError(f"Door event {count} returned {state!r} and signals {observed!r}")

    if run("bad json", False) or "json" not in read("error").lower() or read("next_state") or read("signals"):
        raise RuntimeError("Invalid input should fail with a JSON error and no output.")
    unreal.log("AtlasLua door preview PASS | activations 1, 2 | signals 1, 0 | invalid JSON rejected")


check_door()
