# Copyright Callback LLP. All Rights Reserved.
"""Create a new floor/biome/quest Game Feature using only public owners.

Creates an isolated map without switching or saving the current editor world.
The Wizard and command-line example share the same populate_template recipe.
Destinations must be new. The optional quest completes immediately; extend its
Quest Flow in the owner editor before designing a real objective.

Open the saved floor definition and choose Test saved map to check navigation
in a separate editor process. Set Preview seed and Seed count (1 to 256).
To test a specific exit, put the actor tag FloorTest.Exit on a marker at its
walkable approach. Markers are optional, and each tagged exit is checked.
The map check builds navigation in memory and samples a route from the layout
origin for each seed. It cannot verify a procedural backend, mode, player
count or save. Use the Development game for those checks.

Batch example after creating and saving the example plugin:
UnrealEditor-Cmd.exe <project.uproject> -run=LeFloorSeedTest -Floor=/AtlasFloorExample/World/Floors/Regular/ExampleFloor/DA_Floor.DA_Floor -Seed=29458 -Count=25 -unattended -nullrhi -NoP4
Reports appear under Saved/ModKitFloorTests/<run id>/report.json.
Use Replay seed or set -Count=1 and -Seed=<replaySeed> on the same saved map.
"""
import json
from pathlib import Path
import unreal


def authored_primary_asset_id(asset, expected_type):
    """Read the saved object's own identity before its new Game Feature is registered.

    AssetManager's object lookup only sees already registered assets. Registry tags are
    emitted by the native GetPrimaryAssetId implementation and preserve generated IDs.
    """
    if not unreal.EditorAssetLibrary.save_loaded_asset(asset, only_if_is_dirty=False):
        raise RuntimeError("Could not save " + asset.get_path_name())
    data = unreal.EditorAssetLibrary.find_asset_data(asset.get_path_name())
    asset_type = data.get_tag_value("PrimaryAssetType")
    asset_name = data.get_tag_value("PrimaryAssetName")
    if asset_type != expected_type or not asset_name or asset_name == "None":
        raise RuntimeError("Missing authored primary identity: " + asset.get_path_name())
    identity = unreal.PrimaryAssetId()
    text = asset_type + ":" + asset_name
    if not identity.import_text(text) or identity.export_text() != text:
        raise RuntimeError("Invalid authored primary identity: " + text)
    return identity


def create_example(plugin_name="AtlasFloorExample", content_id="atlas.floor.example", additional_required_plugins=(),
                   *, create_map=None):
    identity = unreal.AMSModAuthoringIdentity()
    identity.set_editor_property("template", unreal.AMSModTemplate.GAMEPLAY_GAME_FEATURE)
    identity.set_editor_property("content_id", content_id)
    identity.set_editor_property("plugin_name", plugin_name)
    identity.set_editor_property("required_plugin_names", list(dict.fromkeys(["ElevatorCore", "AtlasQuestSystem", *additional_required_plugins])))
    request = unreal.AMSNewModRequest()
    request.set_editor_property("identity", identity)
    presentation = unreal.AMSModAuthoringPresentation()
    presentation.set_editor_property("author", "Callback floor authoring example")
    request.set_editor_property("presentation", presentation)
    result = unreal.AMSModAuthoringBlueprintLibrary.create_mod_from_template(request)
    if result is None or not result.get_editor_property("success"):
        raise RuntimeError("Mod Wizard rejected the destination; inspect its validation messages.")
    created = populate_template(plugin_name, content_id, _create_map=create_map)
    created.update(root=result.get_editor_property("mod_root"), manifest=result.get_editor_property("manifest_path"))
    return created


def quest_asset_name(plugin_name):
    # Quest identities use the generated class basename. A shared BP_FloorQuest
    # basename collides when two independently authored mods are registered.
    return "BP_" + plugin_name + "_FloorQuest"


def placement_slots(preset):
    """Campaign and Turbo deliberately share generation slots. Endless has no dedicated boss slot."""
    prefix = "Floor.Flow.Slot."
    regular = [prefix + "Campaign.Tier" + tier for tier in ("One", "Two", "Three")]
    bosses = [prefix + "Campaign.Boss.Tier" + tier for tier in ("One", "Two", "Three")]
    endless = [prefix + "Endless"]
    routes = {"all_regular": regular + endless, "campaign_tiers": regular, "endless": endless,
              "campaign_only": regular, "turbo_only": regular, "existing_pool": [],
              "all_boss_tiers": bosses, "campaign_boss_only": bosses, "turbo_boss_only": bosses,
              "endless_encounter": endless}
    for index, name in enumerate(("one", "two", "three")):
        routes["tier_" + name] = [regular[index]]
        routes["boss_tier_" + name] = [bosses[index]]
    if preset not in routes:
        raise ValueError("Unknown floor placement preset: " + str(preset))
    return routes[preset]


def published_profiles():
    filename = "KletkaLeFloorGenerationProfiles.json"
    paths = (Path(__file__).resolve().parents[2] / "Config/ModContent" / filename,
             Path(unreal.Paths.project_dir()) / "Build/ModKit/Catalogs" / filename)
    catalog = next((path for path in paths if path.is_file()), None)
    if not catalog:
        raise RuntimeError("The published floor profile catalog is missing: " + filename)
    return json.loads(catalog.read_text(encoding="utf-8-sig"))["entries"]


def existing_floor_pool():
    """Use a real base-game tier-one pool from the same public catalog as the ModKit picker."""
    for profile in published_profiles():
        for entry in profile.get("candidates", []):
            if (entry["slot"] == "Floor.Flow.Slot.Campaign.TierOne"
                    and entry["bundle"].startswith("/ElevatorCore/") and entry["weight"] > 0):
                target = unreal.PrimaryAssetId()
                if target.import_text(entry["id"]) and target.export_text() == entry["id"]:
                    return target
    raise RuntimeError("The published floor profile catalog contains no base-game tier-one pool.")


def wants_test_floor(options):
    # Older recipes and automation provided no options and always included a quest.
    return options is None or "TestFloor" in options


def test_floor_drafts(plugin_name, name, content_id, options):
    if not wants_test_floor(options):
        return []
    return draft_addition(plugin_name, name, content_id, preset="endless", options=options)


def populate_test_floor(plugin_name, content_id, options):
    if not wants_test_floor(options):
        return {"plugin": plugin_name, "id": content_id, "assets": []}, None
    result = populate_template(plugin_name, content_id, options=options)
    floor = unreal.load_asset("/" + plugin_name + "/World/Floors/Regular/ExampleFloor/DA_Floor")
    if floor is None:
        raise RuntimeError("Could not reload the new test floor.")
    return result, floor


def plan_addition(plugin_name, name, *, options=None):
    key = f"{plugin_name}_{name}" if name else plugin_name
    folder = "World/Floors/Regular/" + (name or "ExampleFloor") + "/"
    names = ["B_FloorLayout"]
    if options is None or "Quest" in options:
        names.append(quest_asset_name(key))
    names.extend(("DA_Floor", "DA_Bundle", "DA_Biome", "L_" + (name or "ExampleFloor")))
    return dict(assets=[folder + asset for asset in names])


def draft_addition(plugin_name, name, content_id, _create_map=None, preset="all_regular", *, options=None):
    slots = placement_slots(preset)
    paths = plan_addition(plugin_name, name, options=options)["assets"]
    folder = "/" + plugin_name + "/" + paths[0].rsplit("/", 1)[0]
    names = [path.rsplit("/", 1)[1] for path in paths]
    if any(unreal.EditorAssetLibrary.does_asset_exist(folder + "/" + name) or
           unreal.find_object(None, folder + "/" + name + "." + name) for name in names):
        raise RuntimeError("Floor starter destination already contains assets.")
    tools = unreal.AssetToolsHelpers.get_asset_tools()
    assets = []

    def create(name, cls, factory=None):
        if factory is None:
            factory = unreal.DataAssetFactory()
            factory.set_editor_property("data_asset_class", cls)
        asset = tools.create_asset(name, folder, cls, factory)
        if asset is None:
            raise RuntimeError("Could not create " + folder + "/" + name)
        assets.append(asset)
        return asset

    factory = unreal.BlueprintFactory()
    factory.set_editor_property("parent_class", unreal.Actor)
    anchor_bp = create("B_FloorLayout", unreal.Blueprint, factory)
    subobjects = unreal.get_engine_subsystem(unreal.SubobjectDataSubsystem)
    handles = subobjects.k2_gather_subobject_data_for_blueprint(anchor_bp)
    params = unreal.AddNewSubobjectParams()
    params.set_editor_property("parent_handle", handles[0])
    params.set_editor_property("new_class", unreal.LeFloorLayoutComponent)
    params.set_editor_property("blueprint_context", anchor_bp)
    handle, error = subobjects.add_new_subobject(params)
    if str(error):
        raise RuntimeError("Cannot add public floor layout: " + str(error))
    subobjects.rename_subobject(handle, "FloorLayout")
    if not subobjects.make_new_scene_root(handles[0], handle, anchor_bp):
        raise RuntimeError("Cannot make the public static layout the Blueprint root.")
    if not unreal.BlueprintEditorLibrary.compile_blueprint(anchor_bp):
        raise RuntimeError("Public layout Blueprint does not compile.")

    quest = None
    if options is None or "Quest" in options:
        quest = create(names[1], unreal.AtlasQuestBlueprint, unreal.AtlasQuestDefinitionFactory())
        quest_defaults = unreal.get_default_object(quest.generated_class())
        quest_defaults.set_editor_property("display_name", "Visit the example floor")
        quest_defaults.set_editor_property("description", "Starter flow: completes on activation. Add objectives in Quest Flow.")
        quest_defaults.set_editor_property("requires_explicit_acceptance", False)
        if not unreal.BlueprintEditorLibrary.compile_blueprint(quest):
            raise RuntimeError("Owner-created quest does not compile.")
    floor = create("DA_Floor", unreal.LeFloorDataAsset)
    if slots and all(slot.startswith("Floor.Flow.Slot.Campaign.Boss.") for slot in slots):
        floor.set_editor_property("floor_type", unreal.LeFloorType.BOSS)
    title = unreal.new_object(unreal.LeFloorPresentationFragment, outer=floor)
    title.set_editor_property("display_name", "ModKit example floor")
    fragments = [title]
    if quest is not None:
        quests = unreal.new_object(unreal.LeFloorQuestFragment, outer=floor)
        candidate = unreal.LeQuestFloorCandidate()
        candidate.set_editor_property("quest_class", quest.generated_class())
        quests.set_editor_property("quest_candidates", [candidate])
        fragments.append(quests)
    floor.set_editor_property("fragments", fragments)
    entry = unreal.LeBiomeFloorData()
    entry.set_editor_property("floor_data_asset", floor)
    bundle = create("DA_Bundle", unreal.LeFloorBundleDataAsset)
    bundle.set_editor_property("floors", [entry])
    biome = create("DA_Biome", unreal.LeBiomeDataAsset)
    biome.set_editor_property("floors_from_other_bundles", [bundle])
    biome_title = unreal.new_object(unreal.LeFloorPresentationFragment, outer=biome)
    biome_title.set_editor_property("display_name", "ModKit example biome")
    biome.set_editor_property("fragments", [biome_title])

    map_path = folder + "/" + names[-1]
    world, failure = (_create_map or unreal.LeFloorModAuthoringLibrary.create_example_floor_map)(map_path, anchor_bp.generated_class())
    if world is None or str(failure):
        raise RuntimeError(str(failure) or "Could not create isolated example map.")
    floor.set_editor_property("level", world)
    return [*assets, world]


def placement(preset):
    slots = placement_slots(preset)
    pool_id = existing_floor_pool() if preset == "existing_pool" else None
    profile_id = None
    if preset in ("campaign_only", "turbo_only", "campaign_boss_only", "turbo_boss_only"):
        target = ("LeFloorGenerationProfile:DA_CE_FloorGenerationProfile" if preset.startswith("campaign")
                  else "LeFloorGenerationProfile:DA_TE_FloorGenerationProfile")
        row = next((profile for profile in published_profiles() if profile["ownerMount"] == "ElevatorCore"
                    and profile["id"] == target), None)
        profile_id = unreal.PrimaryAssetId()
        if not row or not profile_id.import_text(row["id"]):
            raise RuntimeError("The ModKit floor profile catalog is missing " + target)
    return slots, profile_id, pool_id


def new_floor_action(feature):
    action_class = unreal.load_class(None, "/Script/ElevatorCoreContent.LeGameFeatureAction_AddFloorContent")
    if feature is None or action_class is None:
        raise RuntimeError("Floor owner action or generated Game Feature Data is unavailable.")
    return unreal.new_object(action_class, outer=feature)


def floor_action(feature, assets, targets, entry_id):
    # The optional quest precedes these definitions in both new and legacy drafts.
    floor, bundle, biome, _ = assets[-4:]
    slots, profile_id, pool_id = targets
    action = new_floor_action(feature)
    placements = []
    for slot_name in slots:
        tag = unreal.GameplayTag()
        if not tag.import_text('(TagName="' + slot_name + '")') or not unreal.GameplayTagLibrary.is_gameplay_tag_valid(tag):
            raise RuntimeError("Unregistered floor insertion slot: " + slot_name)
        slot = unreal.LeFloorContentPlacement()
        if slot_name == "Floor.Flow.Slot.Endless":
            slot.set_editor_property("entry_id", entry_id)
        slot.set_editor_property("modding_slot_tag", tag)
        if profile_id:
            slot.set_editor_property("target_profile_id", profile_id)
        placements.append(slot)
    bundle_entry = unreal.LeBundleContentEntry()
    bundle_entry.set_editor_property("bundle", bundle)
    bundle_entry.set_editor_property("placements", placements)
    bundles = unreal.new_object(unreal.LeFloorContentBlock_Bundles, outer=action)
    bundles.set_editor_property("entries", [bundle_entry])
    biome_entry = unreal.LeBiomeContentEntry()
    biome_entry.set_editor_property("biome", biome)
    biomes = unreal.new_object(unreal.LeFloorContentBlock_Biomes, outer=action)
    biomes.set_editor_property("entries", [biome_entry])
    # The bundle registers its contained floor; no duplicate floor contribution.
    blocks = [bundles, biomes]
    if pool_id:
        pool = unreal.LeFloorPoolContentEntry()
        pool.set_editor_property("target_bundle_id", pool_id)
        pool.set_editor_property("floors", [floor])
        pools = unreal.new_object(unreal.LeFloorContentBlock_Pools, outer=action)
        pools.set_editor_property("pools", [pool])
        blocks.append(pools)
    action.set_editor_property("content_blocks", blocks)
    return action


def addition_actions(feature, assets, content_id, preset="all_regular"):
    return [floor_action(feature, assets, placement(preset), content_id + ".floor")]


def populate_template(plugin_name, content_id, preset="endless", _create_map=None, *, options=None):
    """Populate a new mounted Game Feature; preserve every existing editor world."""
    if callable(preset) and _create_map is None:
        _create_map, preset = preset, "endless"
    targets = placement(preset)
    slots, profile_id, pool_id = targets
    feature = unreal.load_asset("/" + plugin_name + "/" + plugin_name)
    if feature is None or list(feature.get_editor_property("actions")):
        raise RuntimeError("Floor starter requires a new empty Game Feature Data.")
    drafts = draft_addition(plugin_name, "", content_id, _create_map, preset, options=options)
    action = floor_action(feature, drafts, targets, "ExampleEndlessFloor")
    feature.set_editor_property("actions", [action])
    assets = [*drafts[:-1], feature]
    map_path = drafts[-1].get_path_name().split(".")[0]
    for asset in assets:
        if not unreal.EditorAssetLibrary.save_loaded_asset(asset, only_if_is_dirty=False):
            raise RuntimeError("Could not save " + asset.get_path_name())
    return {"plugin": plugin_name, "id": content_id,
            "assets": [asset.get_path_name() for asset in assets], "map": map_path,
            "layoutParent": "/Script/Engine.Actor", "slot": slots[0] if slots else "",
            "slots": slots, "existingPool": pool_id.export_text() if pool_id else "",
            "profile": profile_id.export_text() if profile_id else ""}


def _floor_map_issues(report):
    """Read-only checks on inspection data. Do not equate editor layout with runtime readiness."""
    issues = []
    cooked = [entry for entry in report["LayoutOrigins"] if not entry["EditorOnly"]]
    if len(cooked) != 1:
        issues.append(f"Expected one cooked Le Floor Layout component. Found {len(cooked)}.")
    if not any(min(volume["Extent"]) > 0 for volume in report["NavigationBounds"]):
        issues.append("Add a Nav Mesh Bounds Volume around the playable floor to test navigation.")
    keys = {}
    for point in report["PlacementPoints"]:
        key = point["Id"].strip("{}").replace("-", "").lower()
        if not key or not key.strip("0"):
            issues.append(point["Component"] + " has no stable placement key. Recreate this component.")
        elif key in keys:
            issues.append(point["Component"] + " shares a placement key with " + keys[key] + ".")
        else:
            keys[key] = point["Component"]
        if point["RegenerateFromSeed"] and point["InitializeOnBeginPlay"]:
            issues.append(point["Component"] + " must disable Initialize on Begin Play on managed floors.")
    return issues


def inspect_open_floor():
    """Summarize the open floor without changing maps, selecting actors or saving packages."""
    actors = unreal.get_editor_subsystem(unreal.EditorActorSubsystem).get_all_level_actors()
    def xyz(v):
        return [v.x, v.y, v.z]

    report = {"LayoutOrigins": [], "NavigationBounds": [], "PlacementPoints": [], "PlayerStarts": [],
              "ExitMarkers": []}
    for actor in sorted(actors, key=lambda value: value.get_path_name()):
        name = actor.get_path_name()
        for layout in actor.get_components_by_class(unreal.LeFloorLayoutComponent):
            report["LayoutOrigins"].append({"Actor": name, "Location": xyz(layout.get_world_location()),
                                            "EditorOnly": actor.get_editor_property("is_editor_only_actor")
                                            or layout.get_editor_property("is_editor_only")})
        if actor.actor_has_tag("FloorTest.Exit"):
            report["ExitMarkers"].append({"Actor": name, "Location": xyz(actor.get_actor_location())})
        if isinstance(actor, unreal.NavMeshBoundsVolume):
            center, extent = actor.get_actor_bounds(False)
            report["NavigationBounds"].append({"Actor": name, "Center": xyz(center), "Extent": xyz(extent)})
        if isinstance(actor, unreal.PlayerStart):
            report["PlayerStarts"].append({"Actor": name, "Location": xyz(actor.get_actor_location())})
        for point in actor.get_components_by_class(unreal.AtlasActorPlacementComponent):
            report["PlacementPoints"].append({"Component": point.get_path_name(),
                "Location": xyz(actor.get_actor_location()), "Id": point.get_editor_property("placement_id").to_string(),
                "Tags": point.get_editor_property("placement_tags").export_text(),
                "RegenerateFromSeed": point.get_editor_property("regenerate_from_seed"),
                "InitializeOnBeginPlay": point.get_editor_property("initialize_on_begin_play"),
                "BlocksSceneReadiness": point.get_editor_property("blocks_scene_readiness")})
    report["Issues"] = _floor_map_issues(report)
    return report


def verify_example(plugin_name, expected_quest_asset_name=None, expected_preset=None, *, expect_quest=True):
    """Read back authored values and the public map; never saves or activates gameplay."""
    folder = "/" + plugin_name + "/World/Floors/Regular/ExampleFloor"
    if not unreal.EditorAssetLibrary.does_asset_exist(folder + "/DA_Floor"):
        folder = "/" + plugin_name + "/FloorExample"
    feature = unreal.load_asset("/" + plugin_name + "/" + plugin_name)
    floor = unreal.load_asset(folder + "/DA_Floor")
    bundle = unreal.load_asset(folder + "/DA_Bundle")
    biome = unreal.load_asset(folder + "/DA_Biome")
    # Published examples retain their original quest identity; new recipes namespace it.
    quest_path = folder + "/" + (expected_quest_asset_name or quest_asset_name(plugin_name))
    quest = unreal.load_asset(quest_path) if expect_quest else None
    if any(asset is None for asset in (feature, floor, bundle, biome)) or (expect_quest and quest is None):
        raise RuntimeError("Floor example is incomplete.")
    actions = list(feature.get_editor_property("actions"))
    if len(actions) != 1 or actions[0].get_class().get_path_name() != "/Script/ElevatorCoreContent.LeGameFeatureAction_AddFloorContent":
        raise RuntimeError("Public floor action was not persisted.")
    blocks = list(actions[0].get_editor_property("content_blocks"))
    if blocks:
        bundle_blocks = [block for block in blocks if isinstance(block, unreal.LeFloorContentBlock_Bundles)]
        biome_blocks = [block for block in blocks if isinstance(block, unreal.LeFloorContentBlock_Biomes)]
        if len(bundle_blocks) != 1 or len(biome_blocks) != 1:
            raise RuntimeError("Floor starter content blocks were not persisted.")
        bundle_entries = list(bundle_blocks[0].get_editor_property("entries"))
        biome_entries = list(biome_blocks[0].get_editor_property("entries"))
        if len(bundle_entries) != 1 or bundle_entries[0].get_editor_property("bundle") != bundle or \
                len(biome_entries) != 1 or biome_entries[0].get_editor_property("biome") != biome:
            raise RuntimeError("Floor starter definitions were not persisted.")
        slots = list(bundle_entries[0].get_editor_property("placements"))
    else:
        raise RuntimeError("Floor example must use the current content-block authoring schema.")
    slot_names = [str(unreal.GameplayTagLibrary.get_tag_name(slot.get_editor_property("modding_slot_tag"))) for slot in slots]
    # The published sample and standalone generator use Endless. New Wizard projects default to all regular tiers.
    accepted = [placement_slots(preset) for preset in ([expected_preset] if expected_preset else ["endless", "all_regular"])]
    if slot_names not in accepted:
        raise RuntimeError(f"Floor insertion slots differ from the selected preset. Expected {accepted}, found {slot_names}.")
    for slot, name in zip(slots, slot_names):
        if name == "Floor.Flow.Slot.Endless" and str(slot.get_editor_property("entry_id")) != "ExampleEndlessFloor":
            raise RuntimeError("The stable Endless insertion entry ID was not persisted.")
    if expected_preset == "existing_pool":
        pools = [entry for block in blocks if isinstance(block, unreal.LeFloorContentBlock_Pools)
                 for entry in block.get_editor_property("pools")]
        if len(pools) != 1 or pools[0].get_editor_property("target_bundle_id") != existing_floor_pool() or \
                list(pools[0].get_editor_property("floors")) != [floor]:
            raise RuntimeError("The floor was not added to the selected base-game pool.")
    if list(biome.get_editor_property("floors_from_other_bundles")) != [bundle]:
        raise RuntimeError("Biome no longer owns the example bundle.")
    entries = list(bundle.get_editor_property("floors"))
    if len(entries) != 1 or entries[0].get_editor_property("floor_data_asset") != floor:
        raise RuntimeError("Bundle no longer selects the example floor.")
    fragments = list(floor.get_editor_property("fragments"))
    quests = [value for value in fragments if isinstance(value, unreal.LeFloorQuestFragment)]
    candidates = list(quests[0].get_editor_property("quest_candidates")) if len(quests) == 1 else []
    if expect_quest:
        if len(candidates) != 1 or candidates[0].get_editor_property("quest_class") != quest.generated_class():
            raise RuntimeError("Floor quest composition was not persisted.")
        if not unreal.BlueprintEditorLibrary.compile_blueprint(quest):
            raise RuntimeError("Reloaded quest does not compile.")
    elif quests or unreal.EditorAssetLibrary.does_asset_exist(quest_path):
        raise RuntimeError("Unexpected quest in a floor-only starter.")
    map_path = folder + "/L_ExampleFloor"
    level = floor.get_editor_property("level")
    if level is None or level.get_path_name() != map_path + ".L_ExampleFloor":
        raise RuntimeError("Floor map reference was not persisted: " + str(level))
    # Cook & Test reads the world asset; opening it as the active editor map can additionally
    # initialize editor systems. Check for a load-time repair before that separate operation.
    if map_path in [package.get_path_name() for package in unreal.EditorLoadingAndSavingUtils.get_dirty_map_packages()]:
        raise RuntimeError("Reading the saved floor map changed its package. Cook & Test must not require a repair save.")
    # Loading an isolated authored world as the editor map first unloads its package.
    # A Python strong reference here prevents that unload and causes EditorServer's GC guard to fail.
    del level
    world = unreal.EditorLoadingAndSavingUtils.load_map(map_path)
    if world is None:
        raise RuntimeError("Cannot reload the public floor map.")
    if world.get_world_settings().get_class().get_path_name() not in ("/Script/Engine.WorldSettings", "/Script/AtlasGameplayExperienceFrameworkRuntime.AtlasGameplayWorldSettings"):
        raise RuntimeError("Public map retained private game world settings.")
    actors = unreal.get_editor_subsystem(unreal.EditorActorSubsystem).get_all_level_actors()
    layouts = [component for actor in actors for component in actor.get_components_by_class(unreal.LeFloorLayoutComponent)]
    if len(layouts) != 1 or layouts[0].get_editor_property("is_editor_only"):
        raise RuntimeError("Floor map requires exactly one cooked public layout component.")
    if layouts[0].get_owner().get_editor_property("root_component") != layouts[0]:
        raise RuntimeError("Public static layout must be the actor root.")
    nav_bounds = [actor for actor in actors if isinstance(actor, unreal.NavMeshBoundsVolume)]
    if len(nav_bounds) != 1:
        raise RuntimeError("Navigation bounds were not persisted.")
    _, extent = nav_bounds[0].get_actor_bounds(False)
    if min(extent.x, extent.y, extent.z) <= 0:
        raise RuntimeError("Reloaded navigation volume has no brush geometry.")
    return {"Plugin": plugin_name, "Map": map_path, "LayoutComponents": len(layouts),
            "QuestClass": quest.generated_class().get_path_name() if quest else "", "FloorSlotEntries": len(slots),
            "NavigationExtent": [extent.x, extent.y, extent.z], "FloorDiagnostics": inspect_open_floor(), "AssetsSaved": 0}


if __name__ == "__main__":
    created = create_example()
    project = Path(unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir()))
    output = project / "Saved/FloorModExample"
    output.mkdir(parents=True, exist_ok=True)
    (output / "authoring.json").write_text(json.dumps(created, indent=2) + "\n", encoding="utf-8")
