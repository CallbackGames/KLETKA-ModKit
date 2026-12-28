# Copyright Callback LLP. All Rights Reserved.
"""Game and ModKit editor composition of existing Atlas owner authoring tools.

No runtime types or rules live here. Creation failures remove only operation-owned
drafts; save failures retain a journal for resuming without duplicate contributions.
"""
import hashlib
import importlib.util
import os
import json
import math
import re
import runpy
import subprocess
import time
import uuid
from pathlib import Path

import unreal


def prop(obj, name):
    return obj.get_editor_property(name)


def tag(value):
    result = unreal.GameplayTag()
    if value and (not re.fullmatch(r"[A-Za-z0-9_.]+", value) or
                  not result.import_text('(TagName="' + value + '")') or
                  not unreal.GameplayTagLibrary.is_gameplay_tag_valid(result)):
        raise ValueError("Unknown gameplay tag: " + value)
    return result


def load(path, cls):
    obj = unreal.load_asset(path) if path else None
    if obj is None or not isinstance(obj, cls):
        raise ValueError("Select an existing " + cls.__name__ + ": " + str(path))
    return obj


def operation_journal(project, feature_name, name):
    key = hashlib.sha256((feature_name + "/" + name).encode("utf-8")).hexdigest()
    return project / "Saved/AtlasAuthoring/Operations" / (key + ".json")


def install_test_packages(tools, job_path, job, packages):
    dependencies = {str(p): tools["digest"](p / "ams_cooked.json") for p in packages[:-1]}
    if (job["Status"] != "cooked" and dependencies == job.get("TestDependencyReceipts", {})
            and (not dependencies or "InstalledDependencyFingerprints" in job)):
        return
    installed, members, attempt = install_isolated(tools, job_path, packages)
    member = next(reversed(members))
    job.update(Status="installed", InstalledRoot=str(installed), InstallAttempt=attempt,
               TestDependencyReceipts=dependencies, InstalledModRoot=member, InstalledFingerprint=members.pop(member), InstalledDependencyFingerprints=members)
    job.pop("LastLaunch", None)
    job.pop("AuthorPlaytest", None)
    tools["write"](job_path, job)


def install_isolated(tools, job_path, packages):
    installed = job_path.parent / ("TestInstall-" + uuid.uuid4().hex)
    if not packages:
        installed.mkdir()
        return installed, {}, ""
    settings = unreal.get_default_object(unreal.AtlasModdingDeveloperSettings)
    previous = unreal.DirectoryPath()
    previous.import_text(prop(settings, "installed_content_root").export_text())
    members = {}
    try:
        settings.set_editor_property("installed_content_root", unreal.DirectoryPath(path=str(installed)))
        for package in packages:
            result = unreal.AMSModAuthoringBlueprintLibrary.install_mod_locally_for_testing(str(package), False, False)
            if isinstance(result, tuple): result = result[-1]
            if result is None or not prop(result, "success"):
                raise ValueError(f"Native install failed for {package}: " + (str(prop(result, "messages")) if result else "no result"))
            member = str(prop(result, "installed_mod_root"))
            members[member] = tools["installed_fingerprint"](member)
        return installed, members, str(prop(result, "install_attempt_root"))
    finally:
        settings.set_editor_property("installed_content_root", previous)


def inspect_workflow(project, feature_path, asset_name, executable, linux_receipt=""):
    """Cheap UI hints. Mutating operations still verify the selected assets and package."""
    name = feature_path.split("/")[1]
    journal = operation_journal(project, name, asset_name)
    state = {"journal": str(journal)}
    if journal.is_file():
        try:
            data = json.loads(journal.read_text(encoding="utf-8"))
            if data.get("feature") == feature_path:
                state["phase"] = data.get("phase", "")
        except (ValueError, OSError) as exc:
            state["error"] = f"Could not read save journal {journal}: {exc}"
    tool = project / "Tools/ContentModWorkflow.py"
    if not tool.is_file():
        return state
    # Use the owning descriptor even if the plugin sits inside a category folder.
    roots = project / "Plugins/GameFeatures"
    plugin_dir = unreal.PluginBlueprintLibrary.get_plugin_base_dir(name)
    descriptor = (Path(unreal.Paths.convert_relative_path_to_full(plugin_dir)) if plugin_dir else roots / name) / (name + ".uplugin")
    if not descriptor.is_file() or not descriptor.resolve().is_relative_to(roots.resolve()):
        return state
    state["packaged"] = True
    workflow = runpy.run_path(str(tool))
    path = workflow["current_job"](project, descriptor, required=False, linux_receipt=linux_receipt, executable=executable)
    if path is None:
        return state
    state["job"] = str(path)
    try:
        job = workflow["read_job"](path)
        recorded_game = job["GameExecutable"]
        status = job["Status"]
    except (ValueError, OSError, TypeError, KeyError) as exc:
        state["error"] = f"Could not read build record {path}: {exc}. Choose Cook Mod to start a new build."
        return state
    if executable and not linux_receipt and Path(executable).resolve() != Path(recorded_game).resolve():
        return state
    state["status"] = status
    if job.get("Error"):
        state["error"] = job["Error"]
    state["verdict"] = job.get("AuthorPlaytest", {}).get("Verdict", "")
    package = job.get("Package")
    installed = job.get("InstalledModRoot")
    state["package"] = bool(package and (Path(package) / "ams_cooked.json").is_file())
    state["installed"] = bool(installed and (Path(installed) / "ams_manifest.json").is_file())
    state["launch"] = bool(job.get("LastLaunch") and Path(job["LastLaunch"]).is_file())
    return state


def provider_entries(field):
    for filename in unreal.AtlasContentAuthoringOptions.authoring_provider_files(field):
        path = Path(filename)
        yield path, json.loads(path.read_text(encoding="utf-8-sig"))[field]


def addition_recipes():
    recipes = {}
    for owner, provider in provider_entries("AtlasModTemplates"):
        for recipe in provider.get("Templates", []):
            if "AddToExisting" in recipe:
                label = f"{recipe['Label']} ({owner.stem})"
                if label in recipes:
                    raise ValueError(f"Duplicate addition {label} in {owner}")
                if recipe.get("StarterPresetGroup"):
                    recipe = dict(recipe, StarterPresets=provider["StarterPresetGroups"][recipe["StarterPresetGroup"]])
                recipes[label] = owner, recipe
    return recipes


def addition_recipe(label, template_id=""):
    recipes = addition_recipes()
    if template_id:
        matches = [value for value in recipes.values() if value[1]["Id"].casefold() == template_id.casefold()]
        if len(matches) != 1:
            raise ValueError(f"Missing or ambiguous content template {template_id}. Check enabled plugins.")
        choice = matches[0]
    else:
        choice = recipes.get(label)  # Requests from earlier tools use the owner-qualified label.
        if not choice:
            legacy = [(owner, recipe) for owner, recipe in recipes.values()
                      if any(alias and label == f"{alias} ({owner.stem})"
                             for alias in [recipe.get("LegacyLabel"), *recipe.get("LegacyLabels", [])])]
            if len(legacy) == 1:
                choice = legacy[0]
    if not choice:
        raise ValueError("Choose a content addition from an enabled template provider.")
    provider, template = choice
    script = (provider.parent / template["Recipe"]).resolve()
    if not script.is_relative_to(provider.parent.resolve()) or script.suffix != ".py" or not script.is_file():
        raise ValueError(f"Missing addition recipe in {provider.stem}: {template['Recipe']}")
    return provider, template, runpy.run_path(str(script))


def preset_args(template, preset, callback):
    # Old requests and interrupted saves retain their recipe's original defaults.
    if not preset:
        return {}
    choices = [p if isinstance(p, str) else p["Id"] for p in template.get("StarterPresets", [])]
    if preset not in choices:
        raise ValueError(f"Unknown preset {preset} for {template['Id']}. Choose a current preset.")
    import inspect
    return {"preset": preset} if "preset" in inspect.signature(callback).parameters else {}


def option_args(template, selected):
    # Missing means an older caller. An explicit empty list requests the minimal starter.
    if selected is None:
        return {}
    choices = {entry["Id"]: entry for entry in template.get("StarterOptions", [])}
    if (not choices or not isinstance(selected, list) or
            any(not isinstance(key, str) or key not in choices for key in selected) or
            len(set(selected)) != len(selected)):
        raise ValueError(f"Unknown or duplicate starter option for {template['Id']}. Choose current options.")
    for key in selected:
        missing = [required for required in choices[key].get("Requires", []) if required not in selected]
        if missing:
            raise ValueError(f"{key} requires {', '.join(missing)}.")
    return {"options": [key for key in choices if key in selected]}


def addition_primary(template, plugin, name, assets):
    # Only focus a freshly created object. Never open external paths or a map on behalf of a recipe.
    hint = template["AddToExisting"].get("PrimaryAsset", template.get("PrimaryAsset", ""))
    leaf = hint.rsplit("/", 1)[-1].replace("{name}", name).replace("{plugin}", plugin)
    paths = [asset.get_path_name() for asset in assets if not isinstance(asset, unreal.World)]
    return next((path for path in paths if path.rsplit(".", 1)[-1] == leaf), paths[0] if paths else "")


def enemy_types():
    types = []
    for path, entry in provider_entries("AtlasEnemyAuthoring"):
        cls = unreal.load_class(None, entry["ArchetypeClass"])
        if cls:
            types.append((cls, path, entry))
    return types


def enemy_provider(cls, providers):
    matches = [(base, path, entry) for base, path, entry in providers
               if cls and unreal.MathLibrary.class_is_child_of(cls, base)]
    if not matches:
        return None
    closest = [match for match in matches if all(unreal.MathLibrary.class_is_child_of(match[0], parent[0])
                                                 for parent in matches)]
    if len(closest) != 1:
        raise ValueError("Multiple enemy authoring providers match " + cls.get_path_name())
    return closest[0]


def enemy_pawn(archetype):
    cls = prop(archetype, "pawn_class") or prop(archetype, "actor_class")
    return unreal.get_default_object(cls) if cls else None


def enemy_npc(pawn):
    owner = pawn.get_component_by_class(unreal.AtlasNPCComponent) if pawn else None
    return prop(owner, "definition") if owner else None


def blueprint_for(cls):
    if not cls or not cls.get_path_name().endswith("_C"):
        return None
    return unreal.load_asset(cls.get_path_name()[:-2])


def movement_choice(npc):
    return "".join(word.title() for word in prop(npc, "movement_preset").name.split("_"))


def read_enemy_form(form, mount, enemies):
    archetype = prop(form, "enemy_archetype")
    if archetype not in enemies:
        archetype = enemies[0] if len(enemies) == 1 else None
        form.set_editor_property("enemy_archetype", archetype)
    if not archetype:
        form.set_editor_property("loaded_enemy", "")
        return
    if prop(form, "loaded_enemy") == archetype.get_path_name():
        return
    pawn = enemy_pawn(archetype)
    npc = enemy_npc(pawn)
    if not npc or not npc.get_path_name().startswith(mount + "/") or not isinstance(pawn, unreal.Character):
        form.set_editor_property("loaded_enemy", "")
        return
    mesh = pawn.mesh
    attacks = prop(npc, "attacks")
    for field, value in {
        "enemy_name": prop(archetype, "display_name"),
        "enemy_movement": movement_choice(npc),
        "enemy_mesh": prop(mesh, "skeletal_mesh_asset"),
        "enemy_animation": blueprint_for(prop(mesh, "anim_class")),
        "sight_range": prop(prop(npc, "senses"), "sight_distance"),
        "attack_range": prop(attacks[0], "max_distance") if attacks else 0,
        "attack_cooldown": prop(attacks[0], "cooldown") if attacks else 0,
        "loaded_enemy": archetype.get_path_name()
    }.items():
        form.set_editor_property(field, value)


def store_history(project, feature, state, platform):
    """Local receipt hints for the Store page. Uploads revalidate the cook and target independently."""
    name = feature.get_path_name().split("/")[1]
    root = Path(unreal.Paths.convert_relative_path_to_full(unreal.PluginBlueprintLibrary.get_plugin_base_dir(name)))
    tool = project / "Tools/PublishContentMod.py"
    if not tool.is_file() or not (root / "ams_manifest.json").is_file():
        return
    try:
        publishing = runpy.run_path(str(tool))
        if "release_panel" not in publishing:
            return
        read = publishing["read"]
        manifest = read(root / "ams_manifest.json")
        pin = ""
        shown = manifest
        if state.get("package"):
            package = Path(read(state["job"])["Package"])
            cooked = read(package / "ams_manifest.json")
            if (manifest["contentId"] == cooked["contentId"]
                    and manifest["release"]["version"] == cooked["release"]["version"]):
                pin = publishing["digest"](package / "ams_cooked.json")
                shown = cooked
        profile = shown["profile"]
        card = profile["card"]
        desc = card.get("shortDescription", "").strip()
        missing = [k for k, v in (("author", card.get("author")), ("tags", card.get("tags")),
                   ("description", desc and "created by Advanced Modding System" not in desc),
                   ("preview image", card.get("iconPath") or card.get("bannerPath"))) if not v]
        lines = [("Cooked card" if pin else "Draft card") + "  /  " + profile["displayName"] + "  /  " + shown["release"]["version"],
                 desc[:240], "By " + (card.get("author") or "-") + "  /  " + ", ".join(card.get("tags", []))]
        if missing:
            lines.append("Review before publishing: " + ", ".join(missing) + ". Edit in Settings and cook again.")
        state["store_card"] = "\n".join(lines)
        panel = publishing["release_panel"](project, manifest, platform, pin)
        lines = [f'Release {panel["Version"]}   ·   {platform}   ·   Last verified uploads on this computer']
        for provider, row in panel["Stores"].items():
            label = publishing["STORE_LABELS"][provider]
            state["item_" + provider] = row["Item"]
            lines.append(f'{label}   ·   {row["Version"] or "—"}   ·   {row["Status"]}')
        state["store_history"] = "\n".join(lines)
    except (OSError, ValueError, TypeError, KeyError) as error:
        state["store_history"] = f"Cannot read local store history. {error}"


def refresh_workflow(form, include_stores=False):
    feature = prop(form, "game_feature")
    project = Path(unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir()))
    try:
        state = inspect_workflow(project, feature.get_path_name(), prop(form, "name"),
                                 prop(prop(form, "game_executable"), "file_path"), prop(prop(form, "linux_cooking_base"), "file_path")) if feature else {}
        if include_stores and state.get("packaged"):
            store_history(project, feature, state, "Linux" if prop(prop(form, "linux_cooking_base"), "file_path") else "Win64")
        recipes = addition_recipes()
        form.set_editor_property("available_additions", sorted(recipes))
        state["addition_ids"] = [recipes[label][1]["Id"] for label in sorted(recipes)]
        if feature:
            providers = enemy_types()
            mount = "/" + feature.get_path_name().split("/")[1]
            registry = unreal.AssetRegistryHelpers.get_asset_registry()
            registry.scan_paths_synchronous([mount])
            enemies = [row.get_asset() for row in registry.get_assets_by_path(mount, recursive=True)
                       if providers and enemy_provider(row.get_class(), providers)]
            state["enemy"] = bool(enemies)
            read_enemy_form(form, mount, enemies)
    except (ValueError, OSError, KeyError) as exc:
        state = {"error": str(exc)}
    form.set_editor_property("workflow_snapshot", json.dumps(state))


class Authoring:
    def __init__(self, request):
        self.request = request
        self.project = Path(unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir()))
        self.result = dict(success=False, summary="Not completed", feature="", assets=[], messages=[])
        self.assets = []
        self.feature = None
        self.pending_actions = []
        self.pending_scans = []
        self.journal = None

    def message(self, text, asset=None, severity="info"):
        path = asset.get_path_name() if isinstance(asset, unreal.Object) else str(asset or "")
        self.result["messages"].append(dict(severity=severity, asset=path, message=str(text)))

    def require(self, name):
        cls = getattr(unreal, name, None)
        if cls is None:
            raise ValueError(name + " is unavailable. Enable/build its owning Editor module for this product.")
        return cls

    def descriptors(self):
        root = self.project / "Plugins"
        return {p.stem: p for p in root.rglob("*.uplugin")
                if not {"Intermediate", "Saved"}.intersection(p.relative_to(root).parts)}

    def preflight(self):
        r = self.request
        self.recipe = r.get("recipe", "ItemRecipe")
        self.name = r.get("name", "")
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", self.name):
            raise ValueError("Name must start with a letter and contain only letters, digits and underscores (1–64 characters).")
        self.descriptor_paths = self.descriptors()
        self.dependencies = set()
        self.feature_name = r.get("new_feature", "")
        if r.get("feature"):
            self.feature = load(r["feature"], unreal.GameFeatureData)
            self.feature_name = self.feature.get_path_name().split("/")[1]
            if self.feature_name == "Game" or self.feature_name not in self.descriptor_paths:
                raise ValueError("Choose GameFeatureData inside a mounted Game Feature plugin.")
            self.result["feature"] = self.feature.get_path_name()
        elif not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", self.feature_name):
            raise ValueError("Choose a feature or enter a new plugin name (letters, digits and underscores).")
        elif self.feature_name in self.descriptor_paths:
            raise ValueError("Plugin already exists. Select its GameFeatureData instead: " + self.feature_name)
        if not self.feature and (self.project / "Plugins/GameFeatures" / self.feature_name).exists():
            raise ValueError("Feature directory already exists; it will not be overwritten: " + self.feature_name)
        folders = {"ItemRecipe": "Inventory/Crafting", "NPC": "Characters/Enemies", "InteractiveObject": "World/Interaction",
                   "LuaBehavior": "System/Scripts", "ExperienceVariant": "Experiences/Modes"}
        if self.recipe == "OwnerAddition":
            if not self.feature:
                raise ValueError("Select the existing Game Feature that will receive this content.")
            provider, template, self.owner = addition_recipe(r.get("addition", ""), r.get("addition_id", ""))
            self.template_id = template["Id"]
            self.addition_template = template
            self.preset = r.get("addition_preset", "")
            self.draft_args = preset_args(template, self.preset, self.owner["draft_addition"])
            if self.preset:
                if not self.draft_args and not ("addition_actions" in self.owner and
                                                preset_args(template, self.preset, self.owner["addition_actions"])):
                    raise ValueError(f"{template['Label']} cannot apply this preset to existing mods.")
                self.message("Preset: " + next(p if isinstance(p, str) else p["Label"]
                             for p in template["StarterPresets"] if (p if isinstance(p, str) else p["Id"]) == self.preset))
            selection = option_args(template, r.get("addition_options"))
            self.draft_args.update(selection)
            addition = template["AddToExisting"]
            self.gameplay_addition = template.get("BaseTemplate") not in ("CosmeticPack", "UIExtension")
            self.addition_action = addition.get("Action")
            self.addition_plan = None
            if "Registers" in addition:
                # Owners with multiple destinations or structured actions supply one
                # deterministic plan to preview, collision checks and draft creation.
                # The selected variant may change the package list (for example, a projectile).
                planner = self.owner["plan_addition"]
                self.addition_plan = planner(self.feature_name, self.name,
                                             **preset_args(template, self.preset, planner), **selection)
                self.names = self.addition_plan["assets"]
                folders[self.recipe] = ""
                root = self.descriptor_paths[self.feature_name].parent.resolve()
                for source in self.addition_plan.get("source_files", []):
                    target = (root / source).resolve()
                    if not target.is_relative_to(root / "SourceArt") or target.exists():
                        raise ValueError("Destination exists or is outside SourceArt: " + source)
                    self.message("Will create " + source)
                registration = template["Label"] if self.preset else addition["Registers"]
                self.message("Will register " + registration + " in " + self.result["feature"])
            else:
                folders[self.recipe] = addition["Folder"] + "/" + self.name
                self.names = [asset.format(name=self.name) for asset in addition["Assets"]]
                self.message("Will append " + self.addition_action["Class"].rsplit(".", 1)[-1] + " to " + self.result["feature"])
            paths = [folders[self.recipe]] if folders[self.recipe] else []
            if not self.names or any(not re.fullmatch(r"[A-Za-z0-9_]+(/[A-Za-z0-9_]+)*", part)
                                     for part in [*paths, *self.names]) or len({n.casefold() for n in self.names}) != len(self.names):
                raise ValueError(f"Invalid or duplicate addition paths in {provider}")
            self.dependencies.update([provider.stem, *template["RequiredPlugins"]])
        if self.recipe not in folders:
            raise ValueError("Unknown linked asset recipe: " + self.recipe)
        self.folder = ("/" + self.feature_name + "/" + folders[self.recipe]).rstrip("/")
        self.namespace = self.feature_name.lower() + "." + self.name.lower()
        self.owner_name = self.feature_name + "_" + self.name
        self.source = None
        if self.recipe != "OwnerAddition":
            self.folder += "/" + self.name
        if self.recipe == "OwnerAddition":
            previous = self.journal_path(self.feature_name, self.name)
            if previous.is_file():
                phase = json.loads(previous.read_text(encoding="utf-8")).get("phase")
                if phase in ("creating", "prepared", "saving"):
                    raise ValueError("An unfinished operation owns this name. Review the journal or Resume Save.")
        elif self.recipe == "ItemRecipe":
            self.require("AtlasInventoryModAuthoringLibrary")
            self.dependencies.add("AtlasInventorySystem")
            self.source = load(r.get("ingredient"), self.require("AtlasInventoryItemDefinition"))
            self.station = tag(r.get("station_tag", ""))
            if not r.get("station_tag"):
                raise ValueError("Select the station tag used by your test host's AvailableList crafting station.")
            self.names = ["DA_ExampleItem", "DA_ExampleRecipe", "DA_InventoryContent", "B_ExampleStation", "B_IngredientPickup"]
        elif self.recipe == "NPC":
            self.require("AtlasNPCAuthoringLibrary")
            # AI composition is a Source family, not a fictitious plugin dependency.
            self.movement = getattr(unreal.AtlasNPCMovementPreset, re.sub(r"(?<!^)(?=[A-Z])", "_", r.get("movement", "Ground")).upper())
            self.behavior = getattr(unreal.AtlasNPCBehaviorPreset, r.get("behavior", "Passive").upper())
            self.work_action = tag(r.get("work_action", ""))
            if r.get("behavior") == "Worker" and not r.get("work_action"):
                raise ValueError("Worker requires the exact Work Action tag from a target Interaction Option.")
            self.names = ["NPC_" + self.owner_name, "ST_" + self.owner_name, "B_" + self.owner_name]
        elif self.recipe == "InteractiveObject":
            self.source = load(r.get("source_option"), self.require("AtlasInteractionOption"))
            self.actor_template = load(r.get("actor_template"), unreal.Blueprint)
            failure = self.require("AtlasInteractionTemplateLibrary").validate_actor_template(self.actor_template, self.source)
            if str(failure):
                raise ValueError(str(failure))
            self.validate_asset(self.actor_template)
            root = self.actor_template.get_path_name().split("/")[1]
            if root not in ("Game", "Engine", self.feature_name):
                self.dependencies.add(root)
            self.names = ["IO_" + self.owner_name, "IP_" + self.owner_name, "B_" + self.owner_name]
        elif self.recipe == "LuaBehavior":
            self.require("AtlasLuaScript")
            self.require("AtlasDoorComponent")
            self.lua_example_path = Path(unreal.Paths.project_dir()).resolve() / "Plugins/Framework/AtlasLuaFramework/Docs/Examples/CreateLuaDoorExample.py"
            if not self.lua_example_path.is_file():
                raise ValueError("The public Lua door recipe is missing from this editor distribution.")
            self.dependencies.update(("AtlasLuaFramework", "AtlasSaveGameFramework"))
            self.lua_event = tag(r.get("lua_event", ""))
            if not r.get("lua_event"):
                raise ValueError("Choose a registered Lua event tag.")
            groups = [str(value) for value in unreal.get_default_object(unreal.AtlasContentAuthoringOptions).call_method("PersistenceGroupChoices", ())]
            self.lua_group = r.get("lua_persistence_group", "")
            if self.lua_group in ("", "None") and len(groups) == 1:
                self.lua_group = groups[0]
            if self.lua_group.lower() not in {group.lower() for group in groups}:
                raise ValueError("Choose a World Save Group from the host catalogue or a loaded mod world fragment before creating this actor.")
            self.names = ["DA_LuaBehavior", "B_LuaActor"]
        elif self.recipe == "ExperienceVariant":
            self.dependencies.add("AtlasGameplayExperienceFramework")
            self.source = load(r.get("base_experience"), self.require("AtlasGameplayExperienceDefinition"))
            if not prop(self.source, "pack_ids") and prop(self.source, "packs"):
                raise ValueError("Migrate legacy Packs to Pack IDs using the owner tool before creating a variant.")
            suffix = self.feature_name + "_" + self.name
            self.names = [prefix + suffix for prefix in ("DA_", "PACK_", "Launch_", "L_")]
            self.playground_pawn = None
            self.mode_pawn_override = None
            if r.get("pawn_class"):
                self.mode_pawn_override = unreal.load_class(None, r["pawn_class"])
                if not self.mode_pawn_override or not isinstance(unreal.get_default_object(self.mode_pawn_override), unreal.Pawn):
                    raise ValueError("Choose a valid Pawn subclass for the mode.")
            for fragment in prop(self.source, "fragments"):
                if isinstance(fragment, unreal.PawnSetupFragment):
                    pawn_class = prop(fragment, "default_pawn_class")
                    if not self.mode_pawn_override and pawn_class and pawn_class.get_path_name() == "/Game/AtlasExamples/Playground/BP_PlaygroundCharacter.BP_PlaygroundCharacter_C":
                        self.playground_pawn = load("/Game/AtlasExamples/Playground/BP_PlaygroundCharacter", unreal.Blueprint)
                        self.names.extend(["B_" + suffix + "_Character", "DA_" + suffix + "_EquipmentRig"])
                        break
        else:
            raise ValueError("Unsupported recipe: " + self.recipe)
        if self.source:
            root = self.source.get_path_name().split("/")[1]
            if root not in ("Game", "Engine", self.feature_name):
                self.dependencies.add(root)
            self.validate_asset(self.source)
        if self.feature:
            desc = json.loads(self.descriptor_paths[self.feature_name].read_text(encoding="utf-8-sig"))
            declared = {p["Name"] for p in desc.get("Plugins", []) if p.get("Enabled", True)}
            missing = self.dependencies - declared
            if missing and self.recipe not in ("OwnerAddition", "ItemRecipe"):
                raise ValueError("Game Feature descriptor must declare dependencies before creation: " + ", ".join(sorted(missing)))
            self.missing_dependencies = sorted(missing)
            if missing:
                self.message("Creating this content will enable the following plugin dependencies: " + ", ".join(sorted(missing)))
            manifest = self.descriptor_paths[self.feature_name].parent / "ams_manifest.json"
            if (self.recipe != "OwnerAddition" or self.gameplay_addition) and manifest.is_file():
                package = json.loads(manifest.read_text(encoding="utf-8-sig")).get("package", {})
                if package.get("network", {}).get("bCosmeticOnly", False):
                    raise ValueError("This mod declares Cosmetic Only. Change its network policy to gameplay in the Mod Wizard before adding gameplay content.")
        if self.feature and unreal.AtlasContentAuthoringOptions.is_asset_dirty(self.feature):
            raise ValueError("Save the selected Game Feature before creating linked content. Existing unsaved changes are not part of this operation.")
        # A previous layout can own the same logical item at a different package path.
        # Reject the collision during preview, before changing dependencies or writing a journal.
        conflicts = self.addition_plan.get("conflicts", []) if self.recipe == "OwnerAddition" and self.addition_plan else []
        for name in [*self.names, *conflicts]:
            if name in conflicts and not re.fullmatch(r"[A-Za-z0-9_]+(/[A-Za-z0-9_]+)*", name):
                raise ValueError(f"Invalid alternate package path: {name}")
            path = self.folder + "/" + name
            if self.feature and (self.disk_path(path).is_file() or unreal.EditorAssetLibrary.does_asset_exist(path) or
                                 unreal.find_object(None, path + "." + path.rsplit("/", 1)[-1])):
                raise ValueError(f"Destination exists: {path}. Edit it or choose a different name, for example {self.name}2.")
            if name not in conflicts:
                self.message("Will create " + path)
        if self.recipe == "OwnerAddition" and "check_addition" in self.owner:
            self.owner["check_addition"](self.feature)
        if self.recipe == "InteractiveObject":
            self.message("Copies the working actor's components and graph. Host interaction/input and any interactor ability requirements remain part of the selected test Experience.")
        self.message("Required plugin dependencies: " + (", ".join(sorted(self.dependencies)) or "Source owner modules in this product"))
        self.fail_if_errors()

    def fail_if_errors(self):
        if any(m["severity"] == "error" for m in self.result["messages"]):
            raise ValueError("Resolve the linked owner diagnostics before continuing.")

    def validate_asset(self, asset):
        data = unreal.AssetRegistryHelpers.create_asset_data(asset)
        state, errors, warnings = unreal.get_editor_subsystem(unreal.EditorValidatorSubsystem).is_asset_valid(
            data, unreal.DataValidationUsecase.MANUAL)
        for error in errors:
            self.message(error, asset, "error")
        for warning in warnings:
            self.message(warning, asset, "warning")
        if state == unreal.DataValidationResult.INVALID and not errors:
            self.message("Owner validator rejected this asset; inspect Data Validation log.", asset, "error")
        return state

    def create_data(self, name, cls, factory=None):
        if factory is None:
            factory = unreal.DataAssetFactory()
            factory.set_editor_property("data_asset_class", cls)
        asset = unreal.AssetToolsHelpers.get_asset_tools().create_asset(name, self.folder, cls, factory)
        return self.remember(asset)

    def remember(self, asset):
        if asset is None:
            raise RuntimeError("Owner tool did not return an asset. Inspect Output Log.")
        self.assets.append(asset)
        self.result["assets"].append(asset.get_path_name())
        return asset

    def duplicate(self, source, name):
        return self.remember(unreal.AssetToolsHelpers.get_asset_tools().duplicate_asset(name, self.folder, source))

    def ensure_feature(self):
        if self.feature:
            return
        request = unreal.AMSNewModRequest()
        identity = unreal.AMSModAuthoringIdentity()
        identity.set_editor_property("template", unreal.AMSModTemplate.GAMEPLAY_GAME_FEATURE)
        identity.set_editor_property("content_id", self.feature_name.lower() + ".content")
        identity.set_editor_property("plugin_name", self.feature_name)
        identity.set_editor_property("required_plugin_names", sorted(self.dependencies))
        request.set_editor_property("identity", identity)
        result = unreal.AMSModAuthoringBlueprintLibrary.create_mod_from_template(request)
        if result is None or not prop(result, "success"):
            raise RuntimeError("Mod Wizard rejected creation; inspect its report. Partial output is retained.")
        self.feature = load("/" + self.feature_name + "/" + self.feature_name, unreal.GameFeatureData)
        self.result["feature"] = self.feature.get_path_name()
        # Internal Source products keep inactive features Registered for asset discovery.
        descriptor = self.project / "Plugins/GameFeatures" / self.feature_name / (self.feature_name + ".uplugin")
        data = json.loads(descriptor.read_text(encoding="utf-8-sig"))
        data["BuiltInInitialFeatureState"] = "Registered"
        data["Category"] = "Atlas Content"
        descriptor.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    def add_scan(self, asset_type, cls, assets):
        self.pending_scans.append(dict(type=asset_type, cls=cls.static_class().get_path_name(), assets=[a.get_path_name() for a in assets]))

    def journal_path(self, feature_name, name):
        return operation_journal(self.project, feature_name, name)

    def write_journal(self):
        self.journal_file.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.journal_file.with_suffix(".tmp")
        temporary.write_text(json.dumps(self.journal, indent=2), encoding="utf-8")
        os.replace(temporary, self.journal_file)
        self.result["journal"] = str(self.journal_file)

    def disk_path(self, asset_path):
        package = asset_path.split(".")[0]
        prefix = "/" + self.feature_name + "/"
        if not package.startswith(prefix):
            raise ValueError("Operation asset is outside its feature: " + asset_path)
        base = self.descriptor_paths[self.feature_name].parent / "Content"
        relative = package[len(prefix):]
        path = (base / (relative + ".uasset")).resolve()
        if path.with_suffix(".umap").is_file():
            path = path.with_suffix(".umap")
        if not path.is_relative_to(base.resolve()):
            raise ValueError("Invalid operation asset path.")
        return path

    def disk_hash(self, path):
        file = self.disk_path(path)
        return hashlib.sha256(file.read_bytes()).hexdigest() if file.is_file() else None

    def apply_links(self):
        actions = list(prop(self.feature, "actions"))
        for path in self.journal["inventory_content"]:
            content = load(path, self.require("AtlasInventoryContentSet"))
            cls = unreal.load_class(None, "/Script/AtlasInventorySystemRuntime.AtlasGameFeatureAction_AddInventoryContent")
            if not any(a and a.get_class() == cls and prop(a, "content") == content for a in actions):
                action = unreal.new_object(cls, outer=self.feature)
                action.set_editor_property("content", content)
                actions.append(action)
        addition = self.journal.get("owner_action")
        if addition:
            definition = load(addition["asset"], unreal.Object)
            cls = unreal.load_class(None, addition["Class"])
            if not cls:
                raise ValueError("Missing action class " + addition["Class"])
            value = [definition] if addition["Array"] else definition
            if not any(a and a.get_class() == cls and prop(a, addition["Property"]) == value for a in actions):
                action = unreal.new_object(cls, outer=self.feature)
                action.set_editor_property(addition["Property"], value)
                actions.append(action)
        if "owner_links" in self.journal:
            links = self.journal["owner_links"]
            _, template, owner = addition_recipe(links["label"], links["id"])
            if template["Id"] != links["id"]:
                raise ValueError("Template provider changed since creation. Select the original provider before Resume Save.")
            arguments = preset_args(template, links.get("preset", ""), owner["addition_actions"])
            if "options" in links:
                import inspect
                if "options" in inspect.signature(owner["addition_actions"]).parameters:
                    arguments.update(option_args(template, links["options"]))
            actions.extend(owner["addition_actions"](self.feature, self.assets, links["namespace"], **arguments))
        self.feature.set_editor_property("actions", actions)
        entries = [entry.copy() for entry in prop(self.feature, "primary_asset_types_to_scan")]
        for scan in self.journal["scans"]:
            entry = next((e for e in entries if str(prop(e, "primary_asset_type")) == scan["type"]), None)
            if entry is None:
                entry = unreal.PrimaryAssetTypeInfo()
                entry.set_editor_property("primary_asset_type", scan["type"])
                entry.set_editor_property("asset_base_class", unreal.load_class(None, scan["cls"]))
                entries.append(entry)
            paths = list(prop(entry, "specific_assets"))
            for path in scan["assets"]:
                value = unreal.SoftObjectPath(path)
                if value not in paths:
                    paths.append(value)
            entry.set_editor_property("specific_assets", paths)
        self.feature.set_editor_property("primary_asset_types_to_scan", entries)

    def save_asset(self, asset):
        # A single seam for failure-injection acceptance; production always uses the owner editor save.
        saved = (unreal.AtlasContentAuthoringOptions.save_mode_entry_map(asset) if isinstance(asset, unreal.World)
                 else unreal.EditorAssetLibrary.save_loaded_asset(asset, only_if_is_dirty=False))
        if not saved:
            raise RuntimeError("Could not save " + asset.get_path_name() + ". Review the operation journal, then Resume Save; no asset is recreated.")

    def save_operation_asset(self, asset):
        path = asset.get_path_name()
        previous = self.journal["saved"].get(path)
        if previous:
            if self.disk_hash(path) != previous or unreal.AtlasContentAuthoringOptions.is_asset_dirty(asset):
                raise RuntimeError("Previously saved operation asset changed; preserved without overwrite: " + path)
            return
        self.save_asset(asset)
        self.journal["saved"][path] = self.disk_hash(path)
        self.write_journal()
        self.message("Saved", asset)

    def commit(self):
        prepared_types = []
        primary_paths = set()
        for scan in self.journal['scans']:
            info = unreal.PrimaryAssetTypeInfo()
            info.set_editor_property('primary_asset_type', scan['type'])
            info.set_editor_property('asset_base_class', unreal.load_class(None, scan['cls']))
            prepared_types.append(info)
            primary_paths.update(scan['assets'])
        for path in self.journal['inventory_content']:
            content = load(path, self.require('AtlasInventoryContentSet'))
            for field in ('items', 'recipes'):
                primary_paths.update(asset.get_path_name() for asset in prop(content, field) if asset)
        registration = unreal.AtlasContentAuthoringOptions()
        registration.set_editor_property('prepared_primary_asset_types', prepared_types)
        # Only these owner definitions are resolved by Primary Asset ID. Options,
        # profiles and Blueprint templates are linked directly; do not invent
        # Asset Manager types for every UPrimaryDataAsset in an operation.
        primary_assets = [asset for asset in self.assets if asset.get_path_name() in primary_paths]
        if not registration.refresh_created_primary_assets(primary_assets):
            raise RuntimeError("Primary Asset registration failed. Check the owner's type in Asset Manager settings and resolve conflicting IDs before Resume Save.")
        # Owner validators resolve preloaded classes through the on-disk Asset Registry.
        for path in self.journal.get("preload_assets", []):
            blueprint = next(asset for asset in self.assets if asset.get_path_name() == path)
            self.validate_asset(blueprint)
            self.fail_if_errors()
            self.save_operation_asset(blueprint)
            unreal.AssetRegistryHelpers.get_asset_registry().scan_modified_asset_files([str(self.disk_path(path))])
        for asset in self.assets:
            self.validate_asset(asset)
        self.fail_if_errors()
        self.journal["phase"] = "saving"
        self.write_journal()
        for asset in self.assets:
            self.save_operation_asset(asset)
        if self.disk_hash(self.feature.get_path_name()) != self.journal["feature_before"]:
            raise RuntimeError("The Game Feature changed on disk after preparation. Preserved without overwriting its actions; review the journal.")
        if unreal.AtlasContentAuthoringOptions.is_asset_dirty(self.feature):
            raise RuntimeError("The Game Feature has unsaved changes. Save/review those changes before recovery; no actions were overwritten.")
        old_actions = list(prop(self.feature, "actions"))
        old_scans = list(prop(self.feature, "primary_asset_types_to_scan"))
        try:
            self.apply_links()
            self.save_asset(self.feature)
        except Exception:
            self.feature.set_editor_property("actions", old_actions)
            self.feature.set_editor_property("primary_asset_types_to_scan", old_scans)
            # Leave the package dirty deliberately: do not silently discard unrelated editor state.
            raise
        self.journal["phase"] = "complete"
        self.journal["feature_after"] = self.disk_hash(self.feature.get_path_name())
        self.write_journal()
        if self.journal.get("primary_asset") in self.journal["assets"]:
            self.result["primary_asset"] = self.journal["primary_asset"]
        self.result.update(success=True, summary="Linked assets saved. Choose Test to configure the playtest or validate with a Test Experience.")

    def resume(self):
        self.feature = load(self.request.get("feature"), unreal.GameFeatureData)
        self.feature_name = self.feature.get_path_name().split("/")[1]
        self.descriptor_paths = self.descriptors()
        self.journal_file = self.journal_path(self.feature_name, self.request.get("name", ""))
        self.journal = json.loads(self.journal_file.read_text(encoding="utf-8"))
        if self.journal["feature"] != self.feature.get_path_name():
            raise ValueError("Operation belongs to another Game Feature.")
        self.result["feature"] = self.feature.get_path_name()
        if self.journal["phase"] == "complete":
            self.result.update(success=True, summary="This operation is already complete; no assets or actions were duplicated.")
            return
        if self.journal["phase"] not in ("prepared", "saving"):
            raise ValueError("Creation failed before preparation. Review retained diagnostics, then retry Create Linked Assets with the same feature and name.")
        self.assets = [load(path, unreal.Object) for path in self.journal["assets"]]
        self.result["assets"] = list(self.journal["assets"])
        self.message("Resuming saved drafts. Pending unsaved drafts must still be open in this Editor; already saved files are hash-checked before proceeding.")
        self.commit()

    def create(self):
        self.preflight()
        self.ensure_feature()
        self.descriptor_paths = self.descriptors()
        self.journal_file = self.journal_path(self.feature_name, self.name)
        if self.journal_file.is_file():
            previous = json.loads(self.journal_file.read_text(encoding="utf-8"))
            if previous.get("phase") in ("prepared", "saving", "creating"):
                raise ValueError("There is an unfinished operation for this name. Review the operation journal before continuing.")
        if getattr(self, "missing_dependencies", None):
            error = unreal.AtlasContentAuthoringOptions.enable_feature_content_dependencies(self.feature_name, self.missing_dependencies, True)
            if error:
                raise ValueError(str(error))
        self.journal = dict(phase="creating", feature=self.feature.get_path_name(), assets=[], saved={},
                            feature_before=self.disk_hash(self.feature.get_path_name()), inventory_content=[], scans=[])
        self.write_journal()
        if self.recipe == "OwnerAddition":
            if self.addition_plan:
                created = self.owner["draft_addition"](self.feature_name, self.name, self.namespace, **self.draft_args)
            else:
                created = self.owner["draft_addition"](self.folder, self.name, **self.draft_args)
            for asset in created:
                self.remember(asset)
            expected = [self.folder + "/" + name for name in self.names]
            actual = [asset.get_path_name().split(".")[0] for asset in self.assets]
            if sorted(actual) != sorted(expected):
                raise ValueError("The addition did not produce its declared assets: " + ", ".join(expected))
            # Interchange may return imported rig assets in completion order.
            if actual != expected:
                by_path = dict(zip(actual, self.assets))
                self.assets = [by_path[path] for path in expected]
                self.result["assets"] = [asset.get_path_name() for asset in self.assets]
            self.journal["primary_asset"] = addition_primary(
                self.addition_template, self.feature_name, self.name, self.assets)
            if self.addition_action:
                self.journal["owner_action"] = dict(self.addition_action, asset=self.assets[-1].get_path_name())
            if self.addition_plan:
                if self.addition_plan.get("preload"):
                    self.journal["preload_assets"] = [self.assets[i].get_path_name() for i in self.addition_plan["preload"]]
                for index in self.addition_plan.get("inventory", []):
                    self.pending_actions.append(self.assets[index].get_path_name())
                for index, asset_type, *base in self.addition_plan.get("scans", []):
                    self.add_scan(asset_type, self.require(base[0] if base else asset_type), [self.assets[index]])
                if "addition_actions" in self.owner:
                    self.journal["owner_links"] = dict(label=self.request.get("addition", ""), id=self.template_id,
                                                       preset=self.preset, namespace=self.namespace)
                    if "options" in self.draft_args:
                        self.journal["owner_links"]["options"] = self.draft_args["options"]
        elif self.recipe == "ItemRecipe":
            created = unreal.AtlasInventoryModAuthoringLibrary.create_inventory_mod_example(
                self.folder, unreal.Name(self.namespace), self.source, self.station)
            if created is None:
                raise RuntimeError("Inventory helper rejected creation; inspect owner log.")
            content, error = created
            if content is None or str(error):
                raise RuntimeError(str(error))
            self.remember(prop(content, "items")[0]); self.remember(prop(content, "recipes")[0]); self.remember(content)
            self.pending_actions.append(content.get_path_name())
            actor_result = unreal.AtlasInventoryModAuthoringLibrary.create_inventory_example_actors(self.folder, self.source, self.station)
            if actor_result is None:
                raise RuntimeError("Station/pickup authoring failed. Inspect the retained assets.")
            station, pickup, failure = actor_result
            if not station or not pickup or str(failure):
                raise RuntimeError(str(failure))
            self.remember(station); self.remember(pickup)
            self.message("Content contribution linked. Place B_ExampleStation and B_IngredientPickup in the test host. Add game visuals and route an authorized interaction to Submit Craft; the recipe consumes one ingredient and produces one item.", content)
        elif self.recipe == "NPC":
            result = unreal.AtlasNPCAuthoringLibrary.create_npc_template_assets(
                self.folder, self.owner_name, self.movement, self.behavior, self.work_action)
            if not prop(result, "success"):
                raise RuntimeError("; ".join(str(e) for e in prop(result, "errors")))
            definition, tree, blueprint = [self.remember(prop(result, p)) for p in ("definition", "state_tree", "blueprint")]
            self.add_scan("AtlasNPC", unreal.AtlasNPCDefinition, [definition])
            self.message("Place the Blueprint in your test map and configure visuals/navigation. Worker also needs a target with the selected Work Action.", blueprint)
        elif self.recipe == "InteractiveObject":
            option = self.duplicate(self.source, self.names[0])
            profile = self.create_data(self.names[1], unreal.AtlasInteractionProfile)
            profile.set_editor_property("options", [option])
            blueprint = self.duplicate(self.actor_template, self.names[2])
            failure = unreal.AtlasInteractionTemplateLibrary.configure_actor_variant(blueprint, self.source, profile)
            if str(failure):
                raise RuntimeError(str(failure))
            if not unreal.BlueprintEditorLibrary.compile_blueprint(blueprint):
                raise RuntimeError("Interactive variant failed compilation.")
            self.message("Working actor graph/components copied. Configure the new option, place the variant in its test host, and exercise its server execution. Original assets were not changed.", blueprint)
        elif self.recipe == "LuaBehavior":
            script = self.create_data("DA_LuaBehavior", unreal.AtlasLuaScript)
            spec = importlib.util.spec_from_file_location("atlas_lua_door_example", self.lua_example_path)
            example = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(example)
            blueprint = example.create_actor(self.folder, script, self.lua_event, self.lua_group, self.remember)
            self.message("Place B_LuaActor in your floor and call TriggerScript from an authorized interaction. It reads Door State, passes a copied context to Lua API 2, filters the returned channel and calls Set Door Opened. Live changes and quiet restore project the same panel pose. SaveState uses world group " + self.lua_group + "; disk writes remain explicit. BeginPlay only reads the door state; it does not run Lua.", blueprint)
        else:
            self.draft_experience()
        self.journal.update(phase="prepared", assets=[a.get_path_name() for a in self.assets],
                            inventory_content=self.pending_actions, scans=self.pending_scans)
        self.write_journal()
        self.commit()

    def draft_experience(self):
        experience = self.duplicate(self.source, self.names[0])
        if self.mode_pawn_override:
            pawn_setup = next((f for f in prop(experience, "fragments") if isinstance(f, unreal.PawnSetupFragment)), None)
            if not pawn_setup:
                pawn_setup = unreal.new_object(unreal.PawnSetupFragment, outer=experience)
                experience.set_editor_property("fragments", [*prop(experience, "fragments"), pawn_setup])
            pawn_setup.set_editor_property("default_pawn_class", self.mode_pawn_override)
        if self.playground_pawn:
            pawn = self.duplicate(self.playground_pawn, self.names[4])
            # The public playground pawn carries a demo weapon and equipment rig that only exist in the SDK.
            sub = unreal.get_engine_subsystem(unreal.SubobjectDataSubsystem)
            lib = unreal.SubobjectDataBlueprintFunctionLibrary
            components = (lib.get_object_for_blueprint(lib.get_data(h), pawn) for h in sub.k2_gather_subobject_data_for_blueprint(pawn))
            equipment = next(c for c in components if isinstance(c, unreal.AtlasPlayerEquipmentComponent))
            rig = self.duplicate(prop(equipment, "presentation_profile"), self.names[5])
            rig.set_editor_property("rig_id", self.namespace + ".Rig")
            equipment.set_editor_property("presentation_profile", rig)
            equipment.set_editor_property("fallback_equipment", [])
            if not unreal.BlueprintEditorLibrary.compile_blueprint(pawn):
                raise RuntimeError("The new mode's pawn did not compile.")
            self.journal["preload_assets"] = [pawn.get_path_name()]
            for setup in prop(experience, "fragments"):
                if isinstance(setup, unreal.PawnSetupFragment) and prop(setup, "default_pawn_class") == self.playground_pawn.generated_class():
                    setup.set_editor_property("default_pawn_class", pawn.generated_class())
        pack = self.create_data(self.names[1], unreal.AtlasGameplayExperiencePack, unreal.AtlasGameplayExperiencePackFactory())
        fragment = unreal.new_object(unreal.AtlasGameplayGameFeatureFragment, outer=pack)
        fragment.set_editor_property("contribution_id", self.namespace)
        fragment.set_editor_property("plugin_names", [self.feature_name])
        pack.set_editor_property("fragments", [fragment])
        ids = list(prop(experience, "pack_ids"))
        if not ids and prop(experience, "packs"):
            raise ValueError("Migrate the base Experience's legacy Packs to Pack IDs with the owner migration tool first.")
        ids.append(unreal.PrimaryAssetId(unreal.PrimaryAssetType("AtlasGameplayExperiencePack"), prop(pack, "pack_id")))
        experience.set_editor_property("pack_ids", ids)
        self.add_scan("AtlasGameplayExperience", unreal.AtlasGameplayExperienceDefinition, [experience])
        self.add_scan("AtlasGameplayExperiencePack", unreal.AtlasGameplayExperiencePack, [pack])
        entry_map = self.remember(unreal.AtlasContentAuthoringOptions.create_mode_entry_map(self.folder + "/" + self.names[3]))
        launch = self.create_data(self.names[2], unreal.AtlasGameplayExperienceLaunchDefinition)
        launch.set_editor_property("entry_map", entry_map)
        launch.set_editor_property("gameplay_experience_id", unreal.PrimaryAssetId(unreal.PrimaryAssetType("AtlasGameplayExperience"), prop(experience, "experience_id")))
        presentation = prop(launch, "presentation")
        presentation.set_editor_property("title", self.name)
        launch.set_editor_property("presentation", presentation)
        self.add_scan("AtlasGameplayExperienceLaunch", unreal.AtlasGameplayExperienceLaunchDefinition, [launch])
        self.message("Edit the entry map and launch title, then select the new mode in session setup.", launch)

    def server_pie_world(self):
        for world in unreal.EditorLevelLibrary.get_pie_worlds(True):
            state = unreal.GameplayStatics.get_game_state(world)
            if state and state.has_authority():
                return world
        raise ValueError("Start standalone or listen-server PIE with the mod active.")

    def measure_shot(self):
        import math
        world = self.server_pie_world()
        target_tag = self.request.get("damage_target_tag")
        if not target_tag or target_tag == "None":
            raise ValueError("Set Damage Target Tag to the actor tag of a single practice target in Play / Checks.")
        targets = unreal.GameplayStatics.get_all_actors_with_tag(world, target_tag)
        if len(targets) != 1:
            raise ValueError(f"Expected one target tagged {target_tag}; found {len(targets)}.")
        component = targets[0].get_component_by_class(self.require("AtlasHealthComponent"))
        if not component or component.get_current_health() <= 0:
            raise ValueError("Use a living practice target with an Atlas Health component.")
        value = component.get_current_health()
        key = (hash(world), targets[0].get_path_name(), target_tag)
        state = getattr(unreal, "_atlas_modkit_shots", {})
        if state.get("key") != key:
            state = {"key": key, "shots": []}
        stages = ["without the part", "with the part installed", "after removing the part"]
        stage = len(state["shots"])
        if "before" not in state:
            state["before"] = value
            unreal._atlas_modkit_shots = state
            self.result.update(success=True, summary=f"Target HP {value:g}. Fire one comparable shot {stages[stage]} and measure again.")
            return
        if value <= 0 or value >= state["before"]:
            raise ValueError("The target must survive one damaging shot. Restore the target and restart PIE if the measurement was interrupted.")
        state["shots"].append(state.pop("before") - value)
        if len(state["shots"]) < 3:
            self.result.update(success=True, summary=f"Recorded {state['shots'][-1]:g} damage. Prepare the same weapon {stages[stage+1]} and measure before firing.")
            return
        original, modified, removed = state["shots"]
        unreal._atlas_modkit_shots = {}
        passed = not math.isclose(modified, original, rel_tol=1e-4, abs_tol=1e-4) and math.isclose(original, removed, rel_tol=1e-4, abs_tol=1e-4)
        self.result.update(success=passed, summary=f"Observed damage: baseline {original:g}, installed {modified:g}, removed {removed:g}.",
                           baseline=original, installed=modified, removed=removed)

    def profile_setting(self, capture):
        setting = self.request.get("profile_setting_id")
        if not setting or setting == "None":
            raise ValueError("Choose the stable Profile Setting Id under Play / Checks.")
        world = self.server_pie_world()
        pc = unreal.GameplayStatics.get_player_controller(world, 0)
        library = unreal.get_default_object(unreal.load_class(None, "/Script/Engine.SubsystemBlueprintLibrary"))
        settings = None
        for name in ("AtlasPersistentSettingsSubsystem", "AtlasLocalPlayerSubsystem"):
            owner = getattr(unreal, name, None)
            if owner:
                settings = library.call_method("GetLocalPlayerSubSystemFromPlayerController", (pc, owner.static_class()))
                if settings:
                    break
        if not settings or settings.get_readiness() not in (unreal.AtlasReadiness.READY, unreal.AtlasReadiness.OFFLINE) or not settings.get_current_account_id():
            raise ValueError("Open the same local account profile and wait for settings to load.")
        resolved = settings.get_effective_value(setting)
        if not resolved.found:
            raise ValueError("No registered value for setting " + setting)
        platform = unreal.GameplayStatics.get_platform_name()
        profile = hashlib.sha256(settings.get_current_account_id().encode("utf-8")).hexdigest()
        identity = json.dumps([setting, platform, profile], ensure_ascii=False)
        path = self.project / "Saved/AtlasAuthoring/Settings" / (hashlib.sha256(identity.encode("utf-8")).hexdigest() + ".json")
        row = dict(setting=setting, platform=platform, value=resolved.value.export_text(), origin=str(resolved.origin))
        run = [os.getpid(), hash(settings)]
        if capture:
            origins = unreal.AtlasSettingValueOrigin
            if resolved.origin not in (origins.MACHINE, origins.ACCOUNT, origins.PRODUCT_PROFILE, origins.CONTEXT):
                raise ValueError("Change this option from its default and Apply before capturing the profile.")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(dict(run=run, observed=row), indent=2), encoding="utf-8")
            self.result.update(success=True, summary=f"Captured {setting} from {row['origin']} on {platform}. Restart PIE, open the same profile and compare.", setting=row)
            return
        if not path.exists():
            raise ValueError("No capture for this setting, platform and local profile.")
        baseline = json.loads(path.read_text(encoding="utf-8"))
        if baseline["run"] == run:
            raise ValueError("Restart the play session and reload the same profile before comparing.")
        matched = baseline["observed"] == row
        self.result.update(success=matched, summary=f"{setting} {'matches' if matched else 'differs from'} the saved capture on {platform}.",
                           before=baseline["observed"], after=row)

    def quest_receipts(self, capture):
        feature = load(self.request.get("feature"), unreal.GameFeatureData)
        name = feature.get_path_name().split("/")[1]
        world = self.server_pie_world()
        rows = {}
        for owner in unreal.GameplayStatics.get_all_actors_of_class(world, unreal.Actor):
            for manager in owner.get_components_by_class(self.require("AtlasQuestManagerComponent")):
                for view in manager.query_quests(unreal.AtlasQuestListFilter.ALL):
                    if not view.definition:
                        continue
                    prefix = "/" + name + "/"
                    asset = unreal.SystemLibrary.get_soft_object_reference_from_primary_asset_id(view.definition_id)
                    asset_path = asset.get_path_name() if isinstance(asset, unreal.Object) else str(asset or "")
                    if not any(path.startswith(prefix) for path in (asset_path, view.definition.get_path_name(),
                                                                   view.definition.get_class().get_path_name())):
                        continue
                    receipts = sorted(r.transaction_id.export_text() for r in manager.get_quest_reward_receipts(view.instance_id))
                    if len(set(receipts)) != len(receipts):
                        raise ValueError("Duplicate reward receipt: " + view.definition.get_path_name())
                    if receipts:
                        rows[view.instance_id.export_text()] = {"definition": view.definition_id.export_text(),
                                                               "lifecycle": str(view.lifecycle), "receipts": receipts}
        path = self.project / "Saved/AtlasAuthoring/QuestReceipts" / (name + ".json")
        if capture:
            if not rows:
                raise ValueError("Complete a quest from this feature and acknowledge its reward before capture.")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(rows, indent=2), encoding="utf-8")
            self.result.update(success=True, summary=f"Captured {len(rows)} rewarded quests. Save, reload, revisit the reward and compare.", receipts=rows)
        else:
            if not path.exists():
                raise ValueError("Capture the rewarded quest receipts before saving.")
            baseline = json.loads(path.read_text(encoding="utf-8"))
            differences = [key for key in baseline if baseline[key] != rows.get(key)]
            self.result.update(success=not differences, summary="Quest receipts and lifecycle match the capture."
                               if not differences else "Changed or missing quest instances: " + ", ".join(differences),
                               before=baseline, after=rows)

    def trace_interaction(self):
        bindings = getattr(unreal, "_atlas_modkit_interaction_bindings", {})
        live = {}
        def receiver(path):
            def failed(code, detail):
                sender = unreal.find_object(None, path)
                if sender:
                    message = unreal.AtlasInteractionFailureLibrary.get_interaction_failure_text(code, detail)
                    unreal.SystemLibrary.print_string(sender, f"{code}: {message}", duration=5.0)
            return failed
        worlds = unreal.EditorLevelLibrary.get_pie_worlds(True)
        for world in worlds:
            pc = unreal.GameplayStatics.get_player_controller(world, 0)
            if not pc or not pc.is_local_controller():
                continue
            for actor in (pc, pc.get_controlled_pawn(), prop(pc, "player_state")):
                if not actor:
                    continue
                for manager in actor.get_components_by_class(self.require("AtlasInteractionManagerComponent")):
                    path = manager.get_path_name()
                    handler = bindings.get(path) or receiver(path)
                    manager.on_interaction_failed_detailed.add_callable_unique(handler)
                    live[path] = handler
        unreal._atlas_modkit_interaction_bindings = live
        if not live:
            raise ValueError("Start PIE with a local player and an Interaction Manager.")
        self.result.update(success=True, summary=f"Tracing rejected interactions on {len(live)} local player manager(s). Retry the interaction; see the reason in the viewport and Output Log.")

    def craft_exchange(self):
        """Observe a player's authoritative inventory before and after a real station interaction."""
        feature = load(self.request.get("feature"), unreal.GameFeatureData)
        mount = "/" + feature.get_path_name().split("/")[1]
        paths = unreal.AssetRegistryHelpers.get_asset_registry().get_assets_by_path(mount, recursive=True)
        recipes = [a.get_asset() for a in paths if str(a.asset_class_path.asset_name) == "AtlasCraftingRecipeDefinition"]
        if len(recipes) != 1:
            raise ValueError("Select the starter Game Feature containing exactly one recipe.")
        recipe = recipes[0]
        ingredients, effects = list(prop(recipe, "ingredients")), list(prop(recipe, "effects"))
        products = list(prop(effects[0], "product_specs")) if len(effects) == 1 and isinstance(effects[0], unreal.AtlasCraftingProduceItemsEffect) else []
        if len(ingredients) != 1 or len(prop(ingredients[0], "accepted_definitions")) != 1 or len(products) != 1:
            raise ValueError("This exchange check requires one input definition and one Produce Items result.")
        ingredient = prop(ingredients[0], "accepted_definitions")[0]
        product = prop(products[0], "item_definition")
        if not ingredient or not product or ingredient == product:
            raise ValueError("Choose distinct ingredient and product definitions for this check.")
        world = self.server_pie_world()
        pc = unreal.GameplayStatics.get_player_controller(world, 0)
        if not pc or not pc.get_controlled_pawn():
            raise ValueError("Start standalone or listen-server PIE with a possessed player.")
        owners = [pc, pc.get_controlled_pawn(), prop(pc, "player_state")]
        containers = [c for actor in owners if actor for c in actor.get_components_by_class(unreal.AtlasInventoryContainerComponent)]
        if not containers:
            raise ValueError("The possessed player has no inventory containers.")
        amounts = tuple(sum(c.get_total_stack_count_by_definition(item) for c in containers) for item in (ingredient, product))
        if prop(products[0], "min_quantity") != prop(products[0], "max_quantity"):
            raise ValueError("Choose a fixed output quantity for this exchange check.")
        expected = (-prop(ingredients[0], "quantity"), prop(products[0], "min_quantity"))
        previous = getattr(unreal, "_atlas_modkit_craft_baseline", None)
        key = (hash(world), hash(pc.get_controlled_pawn()), recipe.get_path_name())
        if not previous or previous[0] != key:
            if amounts[0] < -expected[0]:
                raise ValueError(f"Give this player at least {-expected[0]} {ingredient.get_name()} and check again.")
            unreal._atlas_modkit_craft_baseline = (key, amounts)
            self.result.update(success=True, summary=f"Recorded inventory {amounts}. Use the station once and select Check PIE Craft Exchange again.")
            return
        unreal._atlas_modkit_craft_baseline = None
        change = tuple(after - before for after, before in zip(amounts, previous[1]))
        self.result.update(success=change == expected, summary=f"Authoritative player inventory changed {change}; expected {expected} (ingredient, product).",
                           before=previous[1], after=amounts, recipe=recipe.get_path_name())

    def offer_dependency_repair(self, messages):
        errors = [m["message"] for m in messages if m["severity"] == "error"
                  and "(AssetValidator_AssetReferenceRestrictions)" in m["message"]]
        if not errors:
            return False
        tool = self.project / "Tools/CookContentMod.py"
        receipt = self.project / "Config/ModKitReleaseManifest.json"
        if not tool.is_file() or not receipt.is_file():
            return False
        base = unreal.PluginBlueprintLibrary.get_plugin_base_dir(self.feature_name)
        if not base:
            return False
        plugin = (Path(unreal.Paths.convert_relative_path_to_full(base)) / (self.feature_name + ".uplugin")).resolve()
        if not plugin.is_relative_to((self.project / "Plugins/GameFeatures").resolve()) or not (plugin.parent / "ams_manifest.json").is_file():
            return False
        cooker = runpy.run_path(str(tool))
        detect = cooker.get("missing_public_plugin_dependencies")
        if not detect:
            return False
        sdk = cooker["read"](receipt)
        if any(self.project / entry["Path"] == plugin for entry in sdk["Files"]):
            return False
        missing = detect(cooker["read"](plugin), sdk, self.project / "Config/ModKitPublicAssets.json", errors, for_repair=True)
        if not missing:
            return False
        owners = sorted(missing)
        examples = "\n".join(f"{owner}: {missing[owner][0]}" for owner in owners)
        prompt = (f"These public assets need plugin dependencies in {plugin.name}:\n\n{examples}\n\n"
                  "Add or enable the listed dependencies in this mod and validate again?")
        if unreal.EditorDialog.show_message("Repair mod dependencies?", prompt, unreal.AppMsgType.YES_NO,
                                            unreal.AppReturnType.NO) != unreal.AppReturnType.YES:
            return False
        error = unreal.AtlasContentAuthoringOptions.enable_feature_content_dependencies(self.feature_name, owners)
        if error:
            raise ValueError(f"Could not update {plugin.name}: {error}")
        return True

    def check_item(self):
        self.feature = load(self.request["feature"], unreal.GameFeatureData)
        name = self.feature.get_path_name().split("/")[1]
        path = self.request.get("item_subject", "")
        if name in ("Game", "Engine") or not path.startswith(f"/{name}/"):
            raise ValueError("Select an item in this mod first.")
        item = load(path, self.require("AtlasInventoryItemDefinition"))
        if item.get_path_name() != path:
            raise ValueError("The item moved. Refresh Content and select it again.")
        state = self.validate_asset(item)
        self.fail_if_errors()
        if state != unreal.DataValidationResult.VALID:
            raise ValueError("No validation verdict for this item. Run Validate Feature and test in Playground.")
        self.result.update(success=True, summary=f"{path} checked. Other assets, host mode and gameplay were not tested.")

    def validate(self, allow_repair=True):
        self.feature = load(self.request.get("feature"), unreal.GameFeatureData)
        self.feature_name = self.feature.get_path_name().split("/")[1]
        if self.feature_name == "Game":
            raise ValueError("Select a feature in its own plugin mount.")
        self.result["feature"] = self.feature.get_path_name()
        first_message = len(self.result["messages"])
        registry = unreal.AssetRegistryHelpers.get_asset_registry()
        data = registry.get_assets_by_path("/" + self.feature_name, recursive=True)
        for entry in data:
            asset = entry.get_asset()
            self.validate_asset(asset)
            if asset and isinstance(asset, unreal.Blueprint) and asset.get_name() in ("B_ExampleStation", "BP_ExampleStation"):
                sub = unreal.get_engine_subsystem(unreal.SubobjectDataSubsystem)
                lib = unreal.SubobjectDataBlueprintFunctionLibrary
                components = [lib.get_object_for_blueprint(lib.get_data(h), asset) for h in sub.k2_gather_subobject_data_for_blueprint(asset)]
                target_type = getattr(unreal, "AtlasInteractionTargetComponent", None)
                station_type = getattr(unreal, "AtlasCraftingStationComponent", None)
                if station_type and any(isinstance(c, station_type) for c in components) and not (target_type and any(isinstance(c, target_type) for c in components)):
                    self.message("This starter station has no Interaction Target component. Connect an authorized Submit Craft through the station or the host and verify it with Measure crafting exchange.", asset, "warning")
        if (allow_repair and self.request.get("interactive_dependency_repair")
                and self.offer_dependency_repair(self.result["messages"][first_message:])):
            del self.result["messages"][first_message:]
            self.message(f"Updated {self.feature_name}.uplugin and repeated asset validation.", self.feature)
            return self.validate(allow_repair=False)
        inventory = getattr(unreal, "AtlasProjectValidationLibrary", None)
        if inventory:
            for issue in inventory.validate_inventory_project_assets_in_roots(["/" + self.feature_name], True):
                self.message(prop(issue, "message"), str(prop(issue, "asset_path")), "error" if "ERROR" in str(prop(issue, "severity")) else "warning")
        if self.request.get("test_experience"):
            experience = load(self.request["test_experience"], self.require("AtlasGameplayExperienceDefinition"))
            plan = unreal.AtlasGameplayExperienceRequestPolicyLibrary.get_experience_plan_with_host_policy(experience)
            for diagnostic in prop(plan, "diagnostics"):
                self.message(str(prop(diagnostic, "code")) + ": " + str(prop(diagnostic, "message")), experience,
                             "error" if "ERROR" in str(prop(diagnostic, "severity")) else "warning")
            if not prop(plan, "valid"):
                self.message("Host-policy plan is invalid.", experience, "error")
            activated = set()
            for entry in prop(plan, "fragments"):
                fragment = prop(entry, "fragment")
                if isinstance(fragment, unreal.AtlasGameplayGameFeatureFragment):
                    activated.update(prop(fragment, "plugin_names"))
            if self.feature_name not in activated and self.request.get("operation") != "preview_mod":
                self.message("Selected Experience does not activate this feature. Add its independent Game Features pack before play.", experience, "error")
            self.message("Host-policy plan resolved. This does not prove actor capabilities, station reachability or gameplay execution.", experience)
        self.fail_if_errors()
        summary = ("Assets and host composition checked. Test gameplay in the editor."
                   if self.request.get("test_experience") else
                   "Assets checked. Host mode and gameplay were not tested. Choose Check host mode to verify a Test Experience.")
        self.result.update(success=True, summary=summary)

    def play(self):
        self.validate()
        experience = load(self.request.get("test_experience"), self.require("AtlasGameplayExperienceDefinition"))
        descriptors = self.descriptors()
        descriptor = json.loads(descriptors[self.feature_name].read_text(encoding="utf-8-sig"))
        if descriptor.get("BuiltInInitialFeatureState") != "Registered":
            raise ValueError("Internal play requires the feature's BuiltInInitialFeatureState to be Registered for asset discovery. Activation stays in the Experience.")
        map_value = self.request.get("test_map", "")
        map_data = unreal.EditorAssetLibrary.find_asset_data(map_value)
        if not map_data.is_valid() or str(map_data.asset_class_path.asset_name) != "World":
            raise ValueError("Choose an existing saved test map.")
        map_path = map_value.split(".")[0]
        # The product selection policy accepts this identity before map defaults.
        identity = str(prop(experience, "experience_id"))
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", identity):
            raise ValueError("Test Experience must have a stable, non-empty Experience ID.")
        output = self.project / "Saved/AtlasAuthoring" / ("play-" + uuid.uuid4().hex)
        output.mkdir(parents=True)
        executable = Path(unreal.Paths.convert_relative_path_to_full(unreal.Paths.engine_dir())) / "Binaries/Win64/UnrealEditor.exe"
        project_file = Path(unreal.Paths.convert_relative_path_to_full(unreal.Paths.get_project_file_path()))
        args = [str(executable), str(project_file), map_path, "-game", "-windowed", "-ResX=1280", "-ResY=720",
                "-nosplash", "-log", "-EnablePlugins=" + self.feature_name, "-Experience=" + identity,
                "-UserDir=" + str(output / "User") + "/", "-abslog=" + str(output / "game.log")]
        if self.request.get("headless", False):
            args.extend(["-nullrhi", "-unattended", "-nosound"])
        process = subprocess.Popen(args, cwd=self.project)
        receipt = dict(args=args, pid=process.pid, experience=experience.get_path_name(), feature=self.feature_name,
                       map=map_path, user_dir=str(output / "User"), status="launched-unverified", log=str(output / "game.log"))
        (output / "launch.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
        self.message("Separate play process launched. Check the Ready Experience and perform the recipe's gameplay steps. Log: " + str(output / "game.log"))
        self.result.update(success=True, summary="Play launched; gameplay acceptance has NOT been recorded.", launch=receipt)

    def preview_mod(self):
        self.validate()
        mount = "/" + self.feature_name + "/"
        registry = unreal.AssetRegistryHelpers.get_asset_registry()
        rows = registry.get_assets_by_path(mount.rstrip("/"), recursive=True)
        providers = enemy_types()
        supported = ("AtlasCosmeticDefinition", "Enemy", "AtlasInventoryItemDefinition",
                     "AtlasGameplayExperienceLaunchDefinition", "World")
        selected = {a.get_path_name(): a for a in unreal.EditorUtilityLibrary.get_selected_assets()
                    if a.get_path_name().startswith(mount) and a != self.feature}
        item_path = self.request.get("item_subject", "")
        if self.request.get("enemy_subject"):
            selected = {self.request["enemy_subject"]: None}
        elif item_path:
            # An explicit Studio selection wins over unrelated Content Browser selections.
            if not item_path.startswith(mount):
                raise ValueError("Select an inventory item in the current mod.")
            selected = {item_path: None}
        if len(selected) > 1:
            raise ValueError(f"Select just one asset in {mount} to preview. Selected: " + ", ".join(sorted(selected)))
        selected_packages = {path.split(".", 1)[0] for path in selected}
        candidates = []
        for row in rows:
            if selected_packages and str(row.package_name) not in selected_packages:
                continue
            kind = str(row.asset_class_path.asset_name)
            if kind not in supported and providers and enemy_provider(row.get_class(), providers):
                kind = "Enemy"
            if kind in supported:
                obj = row.get_asset()
                if obj:
                    candidates.append((kind, obj))
        chosen = [entry for entry in candidates if entry[1].get_path_name() in selected]
        if self.request.get("enemy_subject") and (not chosen or chosen[0][0] != "Enemy"):
            raise ValueError("The selected enemy is absent from the active mod.")
        if item_path and (len(chosen) != 1 or chosen[0][0] != "AtlasInventoryItemDefinition"):
            raise ValueError("This item is missing or has changed. Refresh Content and select the item again.")
        probe = None
        if selected:
            path, asset = next(iter(selected.items()))
            tool = self.project / "Tools/PreviewSelection.py"
            if not tool.is_file():
                tool = self.project / "Scripts/ModKit/PreviewSelection.py"
            if tool.is_file() and asset:
                selection = runpy.run_path(str(tool))
                audio = selection["audition"](unreal, asset)
                if audio:
                    self.message(audio, asset)
                    self.result.update(success=True, summary=audio)
                    return
                if not chosen:
                    probe = selection["preview"](unreal, asset, self.feature)
        if selected and not chosen:
            if probe:
                chosen = [("Selection", asset)]
            else:
                message = f"{path} has no individual preview. Run the entire feature without spawning another asset?"
                if self.request.get("headless"):
                    raise ValueError(message)
                if unreal.EditorDialog.show_message("Test in Editor", message, unreal.AppMsgType.YES_NO) != unreal.AppReturnType.YES:
                    self.result.update(success=True, summary="Preview cancelled. Select a different asset or the feature.")
                    return
        # A mode's entry world and its launch definition form one scenario.
        if not selected:
            for kind in ("AtlasGameplayExperienceLaunchDefinition", "AtlasCosmeticDefinition",
                         "Enemy", "AtlasInventoryItemDefinition", "World"):
                chosen = [entry for entry in candidates if entry[0] == kind]
                if chosen:
                    break
        if not selected and len(chosen) > 1 and chosen[0][0] == "AtlasInventoryItemDefinition":
            # The item/recipe starter contains both the crafted product and its ingredient.
            products = set()
            for row in rows:
                if str(row.asset_class_path.asset_name) == "AtlasCraftingRecipeDefinition":
                    for effect in prop(row.get_asset(), "effects"):
                        if isinstance(effect, unreal.AtlasCraftingProduceItemsEffect):
                            products.update(prop(spec, "item_definition") for spec in prop(effect, "product_specs"))
            outputs = [entry for entry in chosen if entry[1] in products]
            if len(outputs) == 1:
                chosen = outputs
        if len(chosen) > 1:
            names = ", ".join(sorted(obj.get_path_name() for _, obj in chosen))
            raise ValueError(f"Select one asset in {mount} in the Content Browser to playtest: {names}")
        kind, subject = chosen[0] if chosen else ("", None)
        map_path = self.request.get("test_map") or ""
        experience = unreal.load_asset(self.request["test_experience"]) if self.request.get("test_experience") else None
        if kind == "AtlasGameplayExperienceLaunchDefinition":
            entry = prop(subject, "entry_map")
            if not map_path and entry:
                map_path = entry.get_path_name()
            if not experience:
                exp_id = prop(subject, "gameplay_experience_id")
                modes = [row.get_asset() for row in rows if str(row.asset_class_path.asset_name) == "AtlasGameplayExperienceDefinition"]
                experience = next((mode for mode in modes if mode and unreal.SystemLibrary.get_primary_asset_id_from_object(mode) == exp_id), None)
                if not experience:
                    experience = unreal.SystemLibrary.get_soft_object_reference_from_primary_asset_id(exp_id)
                if not experience:
                    raise ValueError(f"Mode {subject.get_name()} cannot resolve its Experience {exp_id}.")
        elif kind == "World" and not map_path:
            map_path = subject.get_path_name()
        playground = "/Game/AtlasExamples/Playground/"
        map_path = map_path or playground + "L_Playground.L_Playground"
        if item_path and not unreal.EditorAssetLibrary.does_asset_exist(playground + "BP_IngredientPickup"):
            raise ValueError("The Playground pickup is missing. Run this item test in a generated ModKit with the Playground installed.")
        if not experience and not self.request.get("test_map") and kind != "World":
            experience = unreal.load_asset(playground + "DA_PlaygroundExperience")
        exp_id = unreal.SystemLibrary.get_primary_asset_id_from_object(experience) if experience else unreal.PrimaryAssetId()
        api = unreal.get_default_object(unreal.AtlasContentAuthoringOptions)
        error = api.call_method("StartModPreview", (self.feature, map_path, exp_id, bool(self.request.get("second_player"))))
        if error:
            raise ValueError(f"{self.feature_name}: {error}")
        started = time.monotonic()
        applied = False
        equipped_pawn = None
        rigs = {}
        next_update = 0.0
        appearance = None
        def watch(_delta):
            nonlocal applied, appearance, next_update, equipped_pawn
            now = time.monotonic()
            if now < next_update:
                return
            next_update = now + 0.1
            try:
                status = str(api.call_method("ModPreviewStatus"))
                worlds = list(unreal.EditorLevelLibrary.get_pie_worlds(False))
                if status in ("Playtest stopped.", "Editor playtest closed."):
                    unreal.unregister_slate_post_tick_callback(handle)
                    return
                if not status.startswith(("Activating ", "Starting PIE ")):
                    raise RuntimeError(status)
                server = next((w for w in worlds if unreal.GameplayStatics.get_game_state(w)
                               and unreal.GameplayStatics.get_game_state(w).has_authority()), None)
                player = unreal.GameplayStatics.get_player_controller(server, 0) if server else None
                pawn = player.get_controlled_pawn() if player else None
                if not pawn:
                    if time.monotonic() - started > 90:
                        raise RuntimeError(f"No possessed player on {map_path} after 90 seconds.")
                    return
                if probe:
                    result = probe(server, pawn)
                    if result:
                        unreal.unregister_slate_post_tick_callback(handle)
                        unreal.log(result)
                        if not self.request.get("headless"):
                            unreal.EditorDialog.show_message(subject.get_name(), result, unreal.AppMsgType.OK)
                    return
                if kind == "AtlasCosmeticDefinition":
                    self.update_preview_rigs(worlds, pawn, rigs, subject)
                    if equipped_pawn != pawn:
                        applied = False
                        appearance = None
                        equipped_pawn = pawn
                if not applied:
                    appearance = self.place_preview_subject(server, pawn, kind, subject)
                    applied = True
                if appearance:
                    owner, registration = appearance
                    realization = owner.get_realization_result(registration)
                    if realization.failure:
                        raise ValueError(f"{subject.get_name()}: {realization.failure}")
                    if not owner.get_spawned_part_actors_for_handle(registration):
                        if now - started > 90:
                            raise ValueError(f"{subject.get_name()}: the appearance actor did not spawn.")
                        return
                    appearance = None
                    unreal.log(f"Mod playtest equipped {subject.get_path_name()} on {pawn.get_path_name()}.")
                if kind != "AtlasCosmeticDefinition":
                    unreal.log(f"Mod playtest ready: {mount} on {map_path}, previewing {subject or self.feature}")
                    unreal.unregister_slate_post_tick_callback(handle)
            except Exception as exc:
                unreal.unregister_slate_post_tick_callback(handle)
                message = f"Mod playtest {self.feature_name}: {exc}"
                unreal.log_error(message)
                if not self.request.get("headless"):
                    unreal.EditorDialog.show_message("Mod playtest", message, unreal.AppMsgType.OK)
        handle = unreal.register_slate_post_tick_callback(watch)
        summary = f"Starting {self.feature_name} on {map_path}."
        if kind == "AtlasInventoryItemDefinition":
            summary += f" Pick up {subject.get_name()} in front of you. Check the icon, held mesh and item action."
        self.result.update(success=True, summary=summary)

    def update_preview_rigs(self, worlds, host, rigs, subject):
        # The stock fitting assets live in the public kit. Keep all changes on PIE pawns.
        for world in worlds:
            for pawn in unreal.GameplayStatics.get_all_actors_of_class(world, unreal.Character):
                if not pawn.player_state or pawn.player_state.get_editor_property("PlayerId") != host.player_state.get_editor_property("PlayerId"):
                    continue
                mesh = pawn.mesh
                key = pawn.get_path_name()
                if key not in rigs:
                    if mesh.skeletal_mesh_asset:
                        continue
                    profiles = list(provider_entries("AtlasPreviewWardrobe"))
                    if len(profiles) != 1:
                        raise ValueError("A preview pawn without a mesh needs one enabled wardrobe fitting profile.")
                    settings = profiles[0][1]
                    body, idle, walk = (unreal.load_asset(settings[key]) for key in ("Body", "Idle", "Walk"))
                    if not all((body, idle, walk)):
                        raise ValueError("The stock fitting mesh or idle/walk animation is missing from this kit.")
                    mesh.set_skeletal_mesh_asset(body)
                    mesh.set_relative_location_and_rotation(unreal.Vector(0,0,-pawn.capsule_component.get_scaled_capsule_half_height()),
                                                           unreal.Rotator(yaw=-90), False, True)
                    mesh.set_editor_property("visibility_based_anim_tick_option", unreal.VisibilityBasedAnimTickOption.ALWAYS_TICK_POSE_AND_REFRESH_BONES,
                                             notify_mode=unreal.PropertyAccessChangeNotifyMode.NEVER)
                    # A head or accessory needs a visible body underneath it.
                    mesh.set_visibility(subject.slot_tag != tag("AccountEconomy.Equipment.Slot.Body"), False)
                    for component in pawn.get_components_by_class(unreal.StaticMeshComponent):
                        if component.get_name().removesuffix("_GEN_VARIABLE") == "Body":
                            component.set_visibility(False, False)
                    rigs[key] = [idle, walk, None]
                rig = rigs[key]
                velocity = pawn.get_velocity()
                moving = math.hypot(velocity.x, velocity.y) > 5
                if rig[2] != moving:
                    mesh.play_animation(rig[int(moving)], True)
                    rig[2] = moving

    def place_preview_subject(self, world, pawn, kind, subject):
        if kind == "AtlasCosmeticDefinition":
            owner = pawn.get_component_by_class(unreal.AtlasAppearanceComponent)
            if not owner:
                raise ValueError("The test pawn needs an Atlas Appearance component to wear this cosmetic.")
            registered = unreal.get_engine_subsystem(unreal.AtlasModCosmeticRegistry).get_selectable_cosmetics()
            if not registered or subject not in registered[0]:
                raise ValueError(f"{subject.get_name()} is absent from the active mod wardrobe registry.")
            handle = owner.add_cosmetic_definition(subject, tag("Cosmetic.Source.User.Mod"), unreal.GameplayTag())
            return owner, handle
        elif kind in ("Enemy", "AtlasInventoryItemDefinition"):
            cls = (prop(subject, "pawn_class") or prop(subject, "actor_class")) if kind == "Enemy" else unreal.load_class(
                None, "/Game/AtlasExamples/Playground/BP_IngredientPickup.BP_IngredientPickup_C")
            if not cls:
                raise ValueError(f"No spawn class for {subject.get_path_name()}")
            distance = 550 if kind == "Enemy" else 220
            origin = pawn.get_actor_location()
            forward = pawn.get_actor_forward_vector()
            location = origin + forward * distance
            rotation = unreal.Rotator(yaw=pawn.get_actor_rotation().yaw + 180) if kind == "Enemy" else unreal.Rotator()
            if kind == "Enemy" and not self.request.get("test_map"):
                setup = enemy_npc(unreal.get_default_object(cls))
                if setup and prop(setup, "movement_preset") == unreal.AtlasNPCMovementPreset.FLYING:
                    location += unreal.Vector(0, 0, 140)
                if setup and prop(setup, "movement_preset") == unreal.AtlasNPCMovementPreset.WALL_CRAWLER:
                    # The surface motor probes during pawn startup, before ordinary gravity can land the pawn.
                    hit = unreal.SystemLibrary.line_trace_single(
                        world, location + unreal.Vector(0, 0, 160), location - unreal.Vector(0, 0, 1500),
                        unreal.TraceTypeQuery.TRACE_TYPE_QUERY1, False, [pawn], unreal.DrawDebugTrace.NONE, True)
                    if not hit:
                        raise ValueError("No supporting surface at the crawler spawn point.")
                    impact = unreal.get_default_object(unreal.GameplayStatics).call_method("BreakHitResult", (hit,))[5]
                    half_height = unreal.get_default_object(cls).capsule_component.get_scaled_capsule_half_height()
                    # Start on the ledge. Pursuit leads over its edge and down its vertical face.
                    wall_pose = unreal.Transform(location=impact + unreal.Vector(0, 0, 95),
                                                 rotation=pawn.get_actor_rotation(), scale=unreal.Vector(2.4, 3, 1.9))
                    gameplay = unreal.get_default_object(unreal.GameplayStatics)
                    wall = gameplay.call_method("BeginDeferredActorSpawnFromClass", (world, unreal.StaticMeshActor, wall_pose,
                                unreal.SpawnActorCollisionHandlingMethod.ALWAYS_SPAWN))
                    if not wall:
                        raise ValueError("Could not place the crawler's Playground wall.")
                    wall.set_replicates(True)
                    wall.static_mesh_component.set_is_replicated(True)
                    wall.static_mesh_component.set_mobility(unreal.ComponentMobility.MOVABLE)
                    wall.static_mesh_component.set_static_mesh(unreal.load_asset("/Engine/BasicShapes/Cube"))
                    wall.static_mesh_component.set_collision_profile_name("BlockAll")
                    wall.static_mesh_component.set_mobility(unreal.ComponentMobility.STATIC)
                    gameplay.call_method("FinishSpawningActor", (wall, wall_pose))
                    location = impact - forward * 65 + unreal.Vector(0, 0, 190 + half_height + 2)
            transform = unreal.Transform(location=location,rotation=rotation)
            gameplay = unreal.get_default_object(unreal.GameplayStatics)
            actor = gameplay.call_method("BeginDeferredActorSpawnFromClass", (world, cls, transform,
                        unreal.SpawnActorCollisionHandlingMethod.ADJUST_IF_POSSIBLE_BUT_DONT_SPAWN_IF_COLLIDING))
            if not actor:
                raise ValueError("No clear space in front of the player for " + subject.get_name())
            gameplay.call_method("FinishSpawningActor", (actor, transform))
            if kind == "Enemy":
                if isinstance(actor, unreal.Pawn) and not actor.get_controller():
                    actor.spawn_default_controller()
            else:
                actor.replace_world_item(subject, 1)
                if actor.get_item_definition() != subject:
                    actor.destroy_actor()
                    raise ValueError(f"Pickup could not initialize {subject.get_path_name()}")

    def edit_enemy(self, operation):
        form = unreal.find_object(None, self.request["form"])
        archetype = prop(form, "enemy_archetype")
        feature = prop(form, "game_feature")
        mount = "/" + feature.get_path_name().split("/")[1] + "/"
        if not archetype or not archetype.get_path_name().startswith(mount):
            raise ValueError("Choose an enemy archetype inside the current mod.")
        pawn = enemy_pawn(archetype)
        bp = blueprint_for(pawn.get_class()) if pawn else None
        npc = enemy_npc(pawn)
        if operation.startswith("open_enemy_"):
            assets = {"open_enemy_pawn": bp, "open_enemy_behavior": npc}
            if npc and prop(npc, "attacks"):
                assets["open_enemy_attack"] = blueprint_for(prop(prop(npc, "attacks")[0], "ability"))
            asset = assets.get(operation)
            if not asset:
                raise ValueError("This enemy has no editable asset for that action.")
            unreal.get_editor_subsystem(unreal.AssetEditorSubsystem).open_editor_for_assets([asset])
            self.result.update(success=True, summary=asset.get_path_name())
            return
        if not bp or not npc or not all(a.get_path_name().startswith(mount) for a in (bp, npc)):
            raise ValueError("The pawn Blueprint and NPC definition must belong to this mod to edit their defaults.")
        mesh = prop(form, "enemy_mesh")
        animation = prop(form, "enemy_animation")
        component = pawn.mesh
        old_anim = blueprint_for(prop(component, "anim_class"))
        visuals_changed = mesh != prop(component, "skeletal_mesh_asset") or animation != old_anim
        if visuals_changed and animation and (not mesh or prop(animation,"target_skeleton") != prop(mesh,"skeleton")):
            raise ValueError("The mesh and animation Blueprint have different skeletons. Select a matching AnimBP.")
        attacks = list(prop(npc, "attacks"))
        name = prop(form, "enemy_name")
        if not str(name).strip():
            raise ValueError("Enter a display name for the enemy.")
        movement = prop(form, "enemy_movement")
        change_movement = movement != movement_choice(npc)
        if change_movement and prop(npc, "movement_profile"):
            raise ValueError("This enemy uses a movement profile. Open Behavior to edit or clear that profile first.")
        with unreal.ScopedEditorTransaction("Configure mod enemy"):
            archetype.modify()
            archetype.set_editor_property("display_name", name)
            npc.modify()
            if change_movement:
                enum_name = re.sub(r"(?<!^)(?=[A-Z])", "_", movement).upper()
                npc.set_editor_property("movement_preset", getattr(unreal.AtlasNPCMovementPreset, enum_name))
                npc.call_method("ApplySelectedMovementPreset")
            senses = prop(npc, "senses")
            senses.set_editor_property("sight_distance", prop(form, "sight_range"))
            npc.set_editor_property("senses", senses)
            if attacks:
                attacks[0].set_editor_property("max_distance", prop(form, "attack_range"))
                attacks[0].set_editor_property("cooldown", prop(form, "attack_cooldown"))
                npc.set_editor_property("attacks", attacks)
            if visuals_changed:
                bp.modify()
                component.modify()
                component.set_skeletal_mesh_asset(mesh)
                component.set_anim_instance_class(animation.generated_class() if animation else None)
        for obj in [npc, archetype] + ([bp] if visuals_changed else []):
            if not unreal.EditorAssetLibrary.save_loaded_asset(obj, only_if_is_dirty=False):
                raise ValueError("Could not save " + obj.get_path_name())
        if operation == "preview_enemy":
            self.request.update(enemy_subject=archetype.get_path_name(), test_map="", test_experience="")
            self.preview_mod()
        else:
            self.result.update(success=True, summary="Saved " + archetype.get_path_name())

    def test_enemy_client(self):
        feature = load(self.request.get("feature"), unreal.GameFeatureData)
        name = feature.get_path_name().split("/")[1]
        providers = enemy_types()
        selected = [a for a in unreal.EditorUtilityLibrary.get_selected_assets()
                    if a.get_path_name().startswith("/" + name + "/") and enemy_provider(a.get_class(), providers)]
        if not selected:
            registry = unreal.AssetRegistryHelpers.get_asset_registry()
            selected = [row.get_asset() for row in registry.get_assets_by_path("/" + name, recursive=True)
                        if providers and enemy_provider(row.get_class(), providers)]
        if len(selected) != 1 or not selected[0].get_path_name().startswith("/" + name + "/"):
            raise ValueError("Select one enemy archetype in this feature in the Content Browser.")
        pawn = prop(selected[0], "pawn_class")
        if not pawn:
            raise ValueError("The selected archetype needs a pawn class.")
        map_path = self.request.get("test_map", "").split(".")[0]
        map_data = unreal.EditorAssetLibrary.find_asset_data(map_path)
        if not map_data.is_valid() or str(map_data.asset_class_path.asset_name) != "World":
            raise ValueError("Choose a saved multiplayer gameplay map with a player pawn and health.")
        _, owner, entry = enemy_provider(selected[0].get_class(), providers)
        runner = (owner.parent / entry.get("ClientTest", "")).resolve()
        if not runner.is_relative_to(owner.parent.resolve()) or runner.suffix != ".py" or not runner.is_file():
            raise ValueError(f"{owner.stem} does not supply a client test for this archetype.")
        output = self.project / "Saved/AtlasAuthoring" / ("enemy-" + uuid.uuid4().hex)
        output.mkdir(parents=True)
        request = output / "request.json"
        culture = self.request.get("preview_culture") or unreal.InternationalizationLibrary.get_current_culture()
        preview = {"culture": culture, "gamepad": self.request.get("preview_gamepad", False),
                   "capture_viewport": self.request.get("capture_client_viewport", True)}
        request.write_text(json.dumps({"enemy": pawn.get_path_name(), "descriptor": str(self.descriptors()[name]),
                                       "preview": preview}), encoding="utf-8")
        executable = Path(unreal.Paths.convert_relative_path_to_full(unreal.Paths.engine_dir())) / "Binaries/Win64/UnrealEditor.exe"
        project = unreal.Paths.convert_relative_path_to_full(unreal.Paths.get_project_file_path())
        prefix = "-ini:EditorPerProjectUserSettings:[/Script/UnrealEd.LevelEditorPlaySettings]:"
        args = [str(executable), project, map_path, "-EnablePlugins=" + name, "-ExecutePythonScript=" + str(runner),
                "-UserDir=" + str(output / "User") + "/", "-abslog=" + str(output / "editor.log"),
                "-culture=" + culture, "-ini:EditorPerProjectUserSettings:[Internationalization]:PreviewGameLanguage=" + culture,
                "-Multiprocess", "-NoLiveCoding", "-NoSteam", "-NoRedpointEOS", "-NetDriverOverrides=/Script/OnlineSubsystemUtils.IpNetDriver",
                "-ini:Engine:[AtlasOnlineServicesFramework]:bApplyInEditor=False", prefix + "PlayNetMode=PIE_ListenServer",
                prefix + "PlayNumberOfClients=2", prefix + "RunUnderOneProcess=True", prefix + "bLaunchSeparateServer=False"]
        process = subprocess.Popen(args, cwd=self.project, env=dict(os.environ, ATLAS_ENEMY_TEST_REQUEST=str(request)))
        self.result.update(success=True, summary="Remote-player test started. Result: " + str(output / "result.json"), pid=process.pid)

    def check_mod(self, plugin):
        # Keep editor validation and on-disk diagnostics independent. Never repair or save here.
        checks = []
        try:
            self.validate(allow_repair=False)
        except Exception as error:
            if not any(row["severity"] == "error" for row in self.result["messages"]):
                self.message(error, severity="error")
        for row in self.result["messages"]:
            level = {"error": "fail", "warning": "warning"}.get(row["severity"], "info")
            checks.append(dict(stage="Editor", status=level, message=(row["asset"] + " " + row["message"]).strip()))
        if not any(row["status"] == "fail" for row in checks):
            checks.append(dict(stage="Feature", status="ok", message="Asset validation completed."))
        registry = unreal.AssetRegistryHelpers.get_asset_registry()
        for entry in registry.get_assets_by_path("/" + plugin.stem, recursive=True):
            asset = entry.get_asset()
            if not asset or unreal.AtlasContentAuthoringOptions.is_asset_dirty(asset):
                checks.append(dict(stage="Saved assets", status="fail", message=str(entry.package_name),
                                   action="Resolve missing or unsaved assets before cooking."))
        runner = runpy.run_path(str(self.project / "Tools/PrepublishChecks.py"))
        report = runner["check"](self.project, plugin, self.request, checks,
                                 unreal.AMSManifestValidationBlueprintLibrary.validate_manifest_file)
        self.result.update(report, success=report["status"] != "fail")

    def packaged(self):
        tool_path = self.project / "Tools/ContentModWorkflow.py"
        if not tool_path.is_file():
            raise ValueError("Cook & Test requires a generated ModKit with Tools/ContentModWorkflow.py.")
        tools = runpy.run_path(str(tool_path))
        feature = load(self.request.get("feature"), unreal.GameFeatureData)
        name = feature.get_path_name().split("/")[1]
        descriptors = self.descriptors()
        if name not in descriptors:
            raise ValueError("Select the GameFeatureData inside the mod plugin.")
        plugin = descriptors[name]
        if not plugin.resolve().is_relative_to(self.project.resolve() / "Plugins/GameFeatures"):
            raise ValueError("Cook & Test only accepts a Game Feature in this ModKit.")
        self.result["feature"] = feature.get_path_name()
        operation = self.request["operation"]
        if operation in ("mod_doctor", "check_release"):
            self.check_mod(plugin)
            return
        linux_receipt = self.request.get("linux_base", "")
        executable = self.request.get("game_executable", "")
        expected_job = self.request.get("expected_job")
        if linux_receipt and operation in ("test_in_game", "install_mod", "launch_mod", "playtest_pass", "playtest_fail"):
            raise ValueError("Test this Linux package in a Linux installation. Clear Linux Cooking Base to run a Windows test here.")
        if operation == "test_in_game" and not executable:
            raise ValueError("Select the installed game executable in Packaged Game before choosing Test in Game.")
        if operation in ("check_modio_target", "workshop_listing"):
            item = self.request.get("published_item_id", "").strip()
            if not re.fullmatch(r"[1-9][0-9]*", item):
                raise ValueError("Enter a numeric store item ID.")
            engine = Path(unreal.Paths.convert_relative_path_to_full(unreal.Paths.engine_dir()))
            python = engine / "Binaries/ThirdParty/Python3/Win64/python.exe"
            command = [str(python), "-I", str(self.project / "Tools/WizardStoreUpload.py"), str(plugin)]
            if operation == "workshop_listing":
                if self.request.get("publish_provider") != "SteamWorkshop" or not self.request.get("confirm_publish_target"):
                    raise ValueError("Select Steam Workshop and confirm the existing item ID.")
                command.extend(["SteamWorkshop", item, "--confirm-existing", "--listing-only",
                                "--listing-platform", "Linux" if linux_receipt else "Win64", "--game", executable])
                summary = "Review the Workshop listing before sending changes. The playable files stay unchanged."
            else:
                command.extend(["ModIo", item, "--check-target", "--game", executable])
                summary = "Sign in to check the mod.io item and its ContentId before cooking."
            subprocess.Popen(command, cwd=self.project, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            self.result.update(success=True, summary=summary)
            return
        dependency_folder = self.request.get("test_dependency_folder", "")
        roots = [self.project / dependency_folder] if dependency_folder else []
        if operation == "export_source":
            exporter = runpy.run_path(str(self.project / "Tools/ExportContentModSource.py"))
            plan = exporter["preview"](plugin)
            output = self.project / "Saved/AtlasAuthoring/Source" / (name + "-" + uuid.uuid4().hex + ".zip")
            output.parent.mkdir(parents=True, exist_ok=True)
            report = output.with_suffix(".json")
            tools["write"](report, plan)
            note = f"{len(plan['Included'])} files included, {len(plan['Skipped'])} paths skipped. Full list: {report}"
            if not self.request.get("headless"):
                unreal.SystemLibrary.launch_url(report.as_uri())
                if unreal.EditorDialog.show_message("Export source ZIP?", note + "\nCreate this local archive?",
                        unreal.AppMsgType.YES_NO) != unreal.AppReturnType.YES:
                    self.result.update(success=True, summary="Preview only. " + note)
                    return
            sha = exporter["export"](plugin, output, expected=plan["Included"])
            self.result.update(success=True, summary=f"Source ZIP: {output}. SHA256: {sha}", source=str(output))
            return
        if operation == "release_summary":
            manifest = tools["read"](plugin.parent / "ams_manifest.json")
            receipt, job = None, None
            try:
                path = tools["current_job"](self.project, plugin, linux_receipt=linux_receipt, executable=executable)
                job = tools["check_ready"](path, local_test=True)
                receipt = tools["read"](Path(job["Package"]) / "ams_cooked.json")
            except (ValueError, OSError) as error:
                self.message(str(error), severity="warning")
            verified, published = {}, {}
            if receipt:
                folder = Path(job["Package"])
                cooked = tools["read"](folder / "ams_manifest.json")
                verified = tools["release_artifact_hashes"](job, cooked, receipt) or {
                    receipt["Platform"]: tools["digest"](folder / "ams_cooked.json")}
                publishing = runpy.run_path(str(self.project / "Tools/PublishContentMod.py"))
                published = publishing["check_published_pins"](self.project, cooked, verified, enforce=False)
            summary = tools["release_summary"](self.project, manifest, receipt, job, dependency_roots=roots,
                                                verified=verified, published=published)
            if linux_receipt and not executable:
                summary["Steam Workshop"] = "Select the Windows game executable for Workshop metadata."
            self.result.update(success=True, summary="\n".join(f"{k}: {v}" for k, v in summary.items()), release=summary)
            return
        if operation in ("cook_mod", "cook_desktop", "test_in_game", "prepare_publish", "publish_mod", "publish_all", "update_release", "select_release"):
            if operation == "test_in_game":
                for entry in unreal.AssetRegistryHelpers.get_asset_registry().get_assets_by_path("/" + name, recursive=True):
                    asset = entry.get_asset()
                    if asset and self.require("AtlasContentAuthoringOptions").is_asset_dirty(asset):
                        self.save_asset(asset)
            self.validate()
            for entry in unreal.AssetRegistryHelpers.get_asset_registry().get_assets_by_path("/" + name, recursive=True):
                asset = entry.get_asset()
                if not asset or self.require("AtlasContentAuthoringOptions").is_asset_dirty(asset):
                    raise ValueError("Save this asset before cooking: " + str(entry.object_path if hasattr(entry, "object_path") else entry.package_name))
        if operation == "cook_desktop":
            editor = Path(unreal.Paths.convert_relative_path_to_full(unreal.Paths.engine_dir()))
            checks = runpy.run_path(str(self.project / "Tools/PlaytestTools.py"))
            queue, receipt, state = checks["queue_desktop"](tools, self.project, plugin, editor, executable)
            self.follow_desktop(queue, receipt, state)
            self.result.update(success=True, summary="Desktop queue started. Keep the editor open for both targets. Report: " + str(receipt))
            return
        if operation == "test_in_game":
            previous = tools["current_job"](self.project, plugin, required=False, executable=executable)
            if previous:
                prior = tools["read"](previous)
                engine = Path(unreal.Paths.convert_relative_path_to_full(unreal.Paths.engine_dir()))
                if tools["can_reuse_cook"](prior, self.project, engine):
                    operation = "launch_mod"
                    expected_job = str(previous)
                    self.message("Reusing the current cook. Checking the package and installing the isolated test copy.")
        if operation in ("cook_mod", "test_in_game"):
            engine = Path(unreal.Paths.convert_relative_path_to_full(unreal.Paths.engine_dir()))
            job_path = tools["start"](self.project, plugin, engine, self.request.get("game_executable", ""), linux_receipt)
            self.message("Cook started in the background. Use Build Status; diagnostics: " + str(job_path.parent))
            self.result.update(success=True, summary="Cook started. Editing can continue, but changing this mod invalidates the result.", job=str(job_path))
            if operation == "test_in_game":
                self.follow_test_cook(tools, plugin, job_path)
                self.result["summary"] = "Cooking this mod. Its isolated test copy will open in the game when ready."
            return
        job_path = tools["current_job"](self.project, plugin, linux_receipt=linux_receipt, executable=executable)
        if expected_job and str(job_path) != expected_job:
            raise ValueError("This playtest was superseded by a newer cook.")
        job = tools["read_job"](job_path)
        admission = job.get("ReceivingGameCheck", {})
        admission_note = ""
        if admission.get("Reason"):
            admission_note = f" Selected game ({admission.get('Stage', 'admission')}): {admission['Reason']}"
        if operation in ("playtest_pass", "playtest_fail"):
            verdict = tools["record_playtest"](job_path, operation == "playtest_pass")
            self.result.update(success=True, summary="Private gameplay test: " + verdict)
            return
        if operation == "cook_status":
            self.message("Build status: " + job["Status"] + ". " + job.get("Error", "") + " Report: " + str(job_path))
            next_action = {
                "starting": "Use Build Status again when cooking has started.",
                "cooking": "The cook is in progress. Check Build Status again.",
                "failed": job.get("Error") or "Open the job log, correct the failure and cook again.",
                "cooked": "Choose Install Test Copy to test these cooked files.",
                "installed": "Choose Launch Game to test the installed copy.",
                "launched-unverified": "Check the change in the game, then publish privately or update the existing release.",
            }.get(job["Status"], "Inspect the job log.")
            self.result.update(success=job["Status"] != "failed", summary=f'Build: {job["Status"]}.{admission_note} {next_action}', job=job)
            return
        if operation in ("select_release", "exclude_release"):
            message = tools["select_release"](job_path, exclude=operation == "exclude_release")
            self.result.update(success=True, summary=message)
            return
        if operation in ("publish_mod", "publish_all", "update_release"):
            provider = self.request.get("publish_provider", "SteamWorkshop")
            if provider not in ("SteamWorkshop", "ModIo"):
                raise ValueError("Choose Steam Workshop or mod.io for direct publishing. Use Export Bundle for manual delivery.")
            python = Path(job["Engine"]) / "Engine/Binaries/ThirdParty/Python3/Win64/python.exe"
            command = [str(python), "-I", str(self.project / "Tools/WizardStoreUpload.py"),
                       str(job_path), "All" if operation == "publish_all" else provider, self.request.get("published_item_id", "")]
            if operation == "publish_all":
                command.extend(["--selected-store", provider])
            if roots:
                command.extend(["--dependency-folder", str(roots[0])])
            if executable:
                command.extend(["--game", executable])
            if operation == "update_release":
                if not self.request.get("published_item_id") or not self.request.get("confirm_publish_target"):
                    raise ValueError("Enter the existing store item ID and confirm the target before updating a release.")
                command.append("--update-release")
            if self.request.get("confirm_publish_target", False):
                command.append("--confirm-existing")
            subprocess.Popen(command, cwd=self.project, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            self.result.update(success=True, summary="Review the target and confirm the upload in the publishing window. It will show the store receipt or the reason for failure.")
            return
        if operation in ("prepare_publish", "export_saved"):
            archived = operation == "export_saved"
            provider = "Manual" if archived else self.request.get("publish_provider", "SteamWorkshop")
            item = "" if archived else self.request.get("published_item_id", "")
            confirmed = self.request.get("confirm_publish_target", False)
            script = self.project / "Tools/PublishContentMod.py"
            if self.request.get("headless", False):
                result = runpy.run_path(str(script))["prepare"](job_path, provider, item, confirmed,
                    dependency_roots=roots, archived=archived, game_executable=executable)
                self.result.update(success=True, summary="Exported locally. " + result["Guide"], publication=result)
                return
            output = job_path.parent / ("Export-" + uuid.uuid4().hex + ".json")
            engine = Path(unreal.Paths.convert_relative_path_to_full(unreal.Paths.engine_dir()))
            python = engine / "Binaries/ThirdParty/Python3/Win64/python.exe"
            command = [str(python), "-I", str(script), "--job", str(job_path), "--provider", provider,
                       "--existing-item-id", item, "--game", executable, "--result", str(output)]
            if roots:
                command.extend(["--dependency-folder", str(roots[0])])
            if confirmed:
                command.append("--confirm-existing")
            if archived:
                command.append("--archived")
            log = output.with_suffix(".log")
            with log.open("w", encoding="utf-8") as stream:
                process = subprocess.Popen(command, cwd=self.project, stdout=stream, stderr=subprocess.STDOUT,
                                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            def observe_export(_delta):
                if process.poll() is None:
                    return
                unreal.unregister_slate_post_tick_callback(handle)
                if process.returncode == 0 and output.exists():
                    unreal.SystemLibrary.launch_url(Path(tools["read"](output)["Guide"]).as_uri())
                else:
                    reason = log.read_text(encoding="utf-8", errors="replace").strip().splitlines()
                    message = (reason[-1] if reason else "Export interrupted.") + "\n" + str(log)
                    unreal.EditorDialog.show_message("Export failed", message, unreal.AppMsgType.OK)
            handle = unreal.register_slate_post_tick_callback(observe_export)
            self.result.update(success=True, summary="Checking files in the background. The export guide will open when ready. Log: " + str(log))
            return
        checks = runpy.run_path(str(self.project / "Tools/PlaytestTools.py"))
        if operation == "test_report":
            result = checks["report"](tools, checks["local_launch"](tools, job_path, job))
            self.result.update(success=True, summary=result)
            if not self.request.get("headless"):
                unreal.EditorDialog.show_message("Test Report", result, unreal.AppMsgType.OK)
            return
        job = tools["check_ready"](job_path, local_test=True)
        if operation == "launch_guest":
            launch, processes = checks["launch_guest"](tools, job_path, job, self.request)
            self.follow_players(tools, checks, job_path, job, processes)
            self.result.update(success=True, summary=launch["Guest"].get("LanWarning", "") +
                " Guest launched. Play → Find Sessions → LAN On → Refresh. Join the host, then choose Test Report.")
            return
        if operation == "compare_download":
            folder = self.request.get("tester_download")
            if not folder:
                raise ValueError("Select the folder containing the tester's downloaded manifest and receipt.")
            self.result.update(success=True, summary=checks["verify_download"](tools, job, self.project / folder))
            return
        exporting = operation == "export_profile"
        packages, plan, changes = checks["resolve"](tools, self.project, job, self.request, exporting=exporting)
        if exporting:
            path = checks["export_profile"](tools, self.project, plan)
            self.result.update(success=True, summary="Exported " + str(path) + "\n" + checks["describe"](plan))
            return
        if operation == "compare_profile" or changes:
            summary = checks["describe"](plan) + "\n" + ("\n".join(changes) or "All package pins match.")
            self.result.update(success=not changes, summary=summary)
            if not self.request.get("headless"):
                unreal.EditorDialog.show_message("Compare Profile", summary, unreal.AppMsgType.OK)
            return
        if self.request.get("test_profile") and not self.request.get("headless"):
            if unreal.EditorDialog.show_message("Install this isolated test profile?", checks["describe"](plan),
                    unreal.AppMsgType.YES_NO) != unreal.AppReturnType.YES:
                self.result.update(success=True, summary="Profile installation cancelled.")
                return
        install_test_packages(tools, job_path, job, packages)
        if operation == "install_mod":
            self.message("Installed an isolated test copy using the native installer. Journal: " + job["InstallAttempt"])
            self.result.update(success=True, summary="Test copy installed. Choose Launch Game and open Mods → Installed." + admission_note, job=job)
            return
        launch, processes = checks["launch"](tools, job_path, job, self.request, packages, plan,
            lambda selected: install_isolated(tools, job_path, selected)[0])
        self.follow_players(tools, checks, job_path, job, processes)
        guide = "Game launched. Open Mods → Installed to inspect the test copy."
        if "Guest" in launch:
            warning = launch.get("LanWarning") or launch["Guest"].get("LanWarning", "")
            guide = ((warning + " " if warning else "") +
                "For local tests choose Continue Offline if store login fails. Host → LAN → at least 2 players. " +
                ("Choose Launch Guest when ready. " if launch["Scenario"] == "LateJoin" else "") +
                "Guest → Find Sessions → LAN On → Refresh → join the host.")
        elif "Migration" in launch:
            guide = "Open the copied save. " + " ".join(launch["Migration"]["Changes"])
        self.message(guide + " Log: " + launch["Log"])
        self.result.update(success=True, summary=guide + " Use Test Report for observed events. Launch record: " + job["LastLaunch"] + admission_note, launch=launch)

    def follow_desktop(self, queue, receipt, state):
        next(queue, None)
        next_check = 0
        def watch(_delta):
            nonlocal next_check
            if time.monotonic() < next_check:
                return
            next_check = time.monotonic() + 2
            try:
                next(queue)
                return
            except StopIteration:
                result = "\n".join(f"{platform}: {stage['Status']} {stage.get('Error', '')}" for platform, stage in state["Stages"].items())
            except Exception as exc:
                result = str(exc)
            unreal.unregister_slate_post_tick_callback(handle)
            unreal.log("Desktop queue: " + result)
            if not self.request.get("headless"):
                unreal.EditorDialog.show_message("Desktop queue", result + "\nExisting release selections are retained.\n" + str(receipt), unreal.AppMsgType.OK)
        handle = unreal.register_slate_post_tick_callback(watch)

    def follow_players(self, tools, checks, job_path, job, processes):
        next_check = 0
        def watch(_delta):
            nonlocal next_check
            if time.monotonic() < next_check:
                return
            next_check = time.monotonic() + 10
            try:
                host = checks["local_launch"](tools, job_path, job)
                checks["report"](tools, host)
                if any(p.poll() is None for p in processes):
                    return
            except Exception as exc:
                unreal.log_warning("Open Test Report to retry: " + str(exc))
            unreal.unregister_slate_post_tick_callback(handle)
        handle = unreal.register_slate_post_tick_callback(watch)

    def follow_test_cook(self, tools, plugin, job_path):
        next_check = 0.0
        def watch(_delta):
            nonlocal next_check
            now = time.monotonic()
            if now < next_check:
                return
            next_check = now + 1
            try:
                job = tools["read_job"](job_path)
                if job["Status"] in ("starting", "cooking"):
                    return
                if job["Status"] != "cooked":
                    raise ValueError(job.get("Error") or job["Status"])
                request = dict(self.request, operation="launch_mod", expected_job=str(job_path))
                result = Authoring(request).run()
                if not result["success"]:
                    raise ValueError(result["summary"])
                unreal.log("Mod playtest: " + result["summary"])
            except Exception as exc:
                unreal.unregister_slate_post_tick_callback(handle)
                message = f"Test in Game stopped for {plugin.stem}: {exc}\n{job_path}"
                unreal.log_error(message)
                if not self.request.get("headless"):
                    unreal.EditorDialog.show_message("Test in Game", message, unreal.AppMsgType.OK)
                return
            unreal.unregister_slate_post_tick_callback(handle)
        handle = unreal.register_slate_post_tick_callback(watch)

    def run(self):
        try:
            operation = self.request.get("operation", "preview")
            if operation == "preview":
                self.preflight()
                self.result.update(success=True, summary="Preview only. No files created.")
            elif operation in ("save_enemy", "preview_enemy", "open_enemy_behavior", "open_enemy_attack", "open_enemy_pawn"):
                self.edit_enemy(operation)
            elif operation == "craft_exchange":
                self.craft_exchange()
            elif operation in ("capture_quest", "compare_quest"):
                self.quest_receipts(operation == "capture_quest")
            elif operation == "trace_interaction":
                self.trace_interaction()
            elif operation == "measure_shot":
                self.measure_shot()
            elif operation in ("capture_setting", "compare_setting"):
                self.profile_setting(operation == "capture_setting")
            elif operation in ("export_source", "export_saved", "select_release", "exclude_release", "check_modio_target", "workshop_listing", "release_summary", "cook_mod", "test_in_game", "cook_status", "install_mod", "launch_mod", "playtest_pass", "playtest_fail", "prepare_publish", "publish_mod", "publish_all", "update_release",
                               "mod_doctor", "check_release", "cook_desktop", "test_report", "launch_guest", "compare_profile", "export_profile", "compare_download"):
                self.packaged()
            elif operation in ("create", "resume", "validate", "check_item", "play", "preview_mod", "test_enemy_client"):
                getattr(self, operation)()
            else:
                raise ValueError("Unknown operation: " + operation)
        except Exception as exc:
            if self.journal and self.journal["phase"] == "creating" and getattr(self, "addition_plan", None):
                # Forced deletion of connected Blueprint, StateTree and World packages
                # can invalidate live class references. Keep the failed graph for review.
                paths = [self.folder + "/" + name for name in self.names]
                retained = [path for path in paths if self.disk_path(path).is_file()
                            or unreal.EditorAssetLibrary.does_asset_exist(path)]
                self.journal.update(phase="creation_failed", retained=retained, error=str(exc))
                self.write_journal()
                self.message("The feature has not been linked. Review retained drafts before retrying: " + str(retained))
            elif self.journal and self.journal["phase"] == "creating":
                # No pre-existing package is ever in this list (preflight rejects each destination).
                # Cleanup happens synchronously before returning control to the author.
                leftovers = []
                for name in reversed(self.names):
                    path = self.folder + "/" + name
                    if unreal.EditorAssetLibrary.does_asset_exist(path) and not unreal.EditorAssetLibrary.delete_asset(path):
                        leftovers.append(path)
                self.journal.update(phase="creation_failed", retained=leftovers, error=str(exc))
                self.write_journal()
                self.message("Preparation failed before linking the feature. New drafts were removed; retry the same name. Retained paths: " + str(leftovers))
            self.message(str(exc), severity="error")
            self.result.update(success=False, summary="Stopped: " + str(exc))
            unreal.log_warning(self.result["summary"])
        return self.result


def run_request_file(path):
    path = Path(path)
    result = Authoring(json.loads(path.read_text(encoding="utf-8-sig"))).run()
    Path(str(path) + ".result.json").write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    return result
