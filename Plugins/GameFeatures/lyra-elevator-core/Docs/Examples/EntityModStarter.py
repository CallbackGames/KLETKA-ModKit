# Copyright Callback LLP. All Rights Reserved.
"""Entity + public component + isolated playable floor. No private actor parents or base assets are edited."""
import importlib.util
import json
from pathlib import Path
import unreal


class ExampleGraph:
    """Small checked graph writer shared by the owner recipes; failures stop authoring."""
    E, P = unreal.BlueprintEditorLibrary, unreal.BlueprintGraphPin

    def __init__(self, blueprint):
        self.blueprint = blueprint
        self.graph = unreal.BlueprintGraphEditor.get_graph_editor_by_name(blueprint, "EventGraph")

    def pin(self, node, name):
        found = [p for p in self.E.list_all_pins(node) if str(self.P.get_pin_name(p)) == name] if node else []
        if len(found) != 1:
            raise RuntimeError("Expected one graph pin: " + name)
        return found[0]

    def link(self, a, output, b, input):
        if not self.P.try_create_connection(self.pin(a, output), self.pin(b, input)):
            raise RuntimeError("Could not connect " + output + " -> " + input)

    def value(self, node, name, value):
        if not self.P.set_pin_value(self.pin(node, name), str(value)):
            raise RuntimeError("Could not set pin " + name)

    def call(self, path):
        node = self.graph.add_call_function_node(path)
        if not node:
            raise RuntimeError("Missing public function " + path)
        return node

    def action(self, name):
        matches = [str(a) for a in self.graph.list_available_nodes([]) if str(a).split("|")[-1] == name]
        if len(matches) != 1:
            raise RuntimeError("Expected one graph action " + name + ": " + str(matches))
        return self.graph.create_node_from_name(matches[0], unreal.Vector2D(0, 0), [])

    def member(self, name, owner=""):
        node = self.graph.add_get_member_variable_node(name, owner)
        if not node:
            raise RuntimeError("Missing public member " + name)
        return node

    def event(self, name):
        return self.E.add_event_override(self.blueprint, name, unreal.IntPoint(0, 0))

    def branch(self, previous, condition, output="ReturnValue", route="then"):
        node = self.graph.add_branch_node()
        self.link(previous, route, node, "execute")
        self.link(condition, output, node, "Condition")
        return node

    def valid(self, previous, value, output="ReturnValue"):
        check = self.call("/Script/Engine.KismetSystemLibrary:IsValid")
        self.link(value, output, check, "Object")
        return self.branch(previous, check)

    def compile(self):
        fixed = unreal.get_default_object(unreal.load_class(None, '/Script/AtlasContentEditor.AtlasPlaygroundAuthoringLibrary')).call_method('EnsureExampleNodeIds', (self.blueprint,))
        if fixed is None or fixed[-1]:
            raise RuntimeError("Invalid example graph identities: " + str(fixed))
        for i, node in enumerate(self.graph.list_all_nodes()):
            self.E.set_node_pos(node, unreal.IntPoint((i % 6) * 350, (i // 6) * 250))
        if not self.E.compile_blueprint(self.blueprint):
            raise RuntimeError("Example graph does not compile: " + self.blueprint.get_path_name())


def author_familiar(blueprint):
    """Claim on authoritative player overlap; follow the PlayerState's current pawn."""
    g = ExampleGraph(blueprint)
    familiar = g.member("Familiar")
    authority = g.call("/Script/Engine.Actor:HasAuthority")
    overlap = g.event("ReceiveActorBeginOverlap")
    gate = g.branch(overlap, authority)
    cast = g.action("CastToPawn")
    g.link(gate, "then", cast, "execute")
    g.link(overlap, "OtherActor", cast, "Object")
    player = g.call("/Script/Engine.Pawn:IsPlayerControlled")
    g.link(cast, "AsPawn", player, "self")
    player_gate = g.branch(cast, player)
    owner = g.call("/Script/RoguelikeCoreComponents.RoFamiliarComponent:GetOwningPlayer")
    g.link(familiar, "Familiar", owner, "self")
    claimed = g.valid(player_gate, owner)
    state = g.member("PlayerState", "/Script/Engine.Pawn")
    g.link(cast, "AsPawn", state, "self")
    state_valid = g.call("/Script/Engine.KismetSystemLibrary:IsValid")
    g.link(state, "PlayerState", state_valid, "Object")
    claim_gate = g.branch(claimed, state_valid, route="else")
    assign = g.call("/Script/RoguelikeCoreComponents.RoFamiliarComponent:SetOwningPlayer")
    g.link(claim_gate, "then", assign, "execute")
    g.link(familiar, "Familiar", assign, "self")
    g.link(state, "PlayerState", assign, "Player")
    tick = g.event("ReceiveTick")
    tick_gate = g.branch(tick, authority)
    pawn = g.call("/Script/RoguelikeCoreComponents.RoFamiliarComponent:GetOwningPawn")
    g.link(familiar, "Familiar", pawn, "self")
    pawn_gate = g.valid(tick_gate, pawn)
    target = g.call("/Script/RoguelikeCoreComponents.RoFamiliarComponent:GetLocationToStickAroundPawn")
    g.link(familiar, "Familiar", target, "self")
    position = g.call("/Script/Engine.Actor:K2_GetActorLocation")
    move = g.call("/Script/Engine.KismetMathLibrary:VInterpTo")
    g.link(position, "ReturnValue", move, "Current")
    g.link(target, "ReturnValue", move, "Target")
    g.link(tick, "DeltaSeconds", move, "DeltaTime")
    g.value(move, "InterpSpeed", "4.0")
    apply = g.call("/Script/Engine.Actor:K2_SetActorLocation")
    g.link(pawn_gate, "then", apply, "execute")
    g.link(move, "ReturnValue", apply, "NewLocation")
    g.value(apply, "bSweep", "true")
    g.graph.add_comment_node("Server claims the first overlapping player's PlayerState. Later overlaps cannot steal it. The current pawn is re-queried after respawn; movement replicates from authority.", unreal.Vector2D(-40, -110), unreal.Vector2D(1800, 100))
    g.compile()


def author_boss(blueprint, quest_id, victory_event, *, with_loot=True):
    """Two health-driven phases; death closes the encounter once on authority."""
    g = ExampleGraph(blueprint)
    encounter = g.member("Encounter")
    authority = g.call("/Script/Engine.Actor:HasAuthority")
    begin = g.event("ReceiveBeginPlay")
    gate = g.branch(begin, authority)
    state = g.call("/Script/RoguelikeCoreComponents.RoBossEncounterComponent:GetEncounterState")
    g.link(encounter, "Encounter", state, "self")
    fields = g.action("BreakRoBossEncounterState")
    g.link(state, "ReturnValue", fields, "RoBossEncounterState")
    fresh = g.call("/Script/Engine.KismetMathLibrary:EqualEqual_ByteByte")
    g.link(fields, "Status", fresh, "A")
    g.value(fresh, "B", "0")  # ERoBossEncounterStatus::NotStarted
    fresh_gate = g.branch(gate, fresh)
    # Restored running/completed encounters keep their phase and identity.
    start = g.call("/Script/RoguelikeCoreComponents.RoBossEncounterComponent:StartConfiguredEncounter")
    g.link(fresh_gate, "then", start, "execute")
    g.link(encounter, "Encounter", start, "self")
    tick = g.event("ReceiveTick")
    tick_gate = g.branch(tick, authority)
    health = g.member("Health")
    fraction = g.call("/Script/AtlasAbilitiesSystemRuntime.AtlasHealthComponent:GetHealthFraction")
    g.link(health, "Health", fraction, "self")
    phase = g.call("/Script/RoguelikeCoreComponents.RoBossEncounterComponent:SubmitSignal")
    g.link(tick_gate, "then", phase, "execute")
    g.link(encounter, "Encounter", phase, "self")
    g.value(phase, "Signal", '(TagName="Event.Boss.Input.HealthFraction")')
    g.link(fraction, "ReturnValue", phase, "Value")
    # Resolve behavior from persisted encounter state, including a restored phase Two.
    # SetGait changes the native motor's speed without restarting AI or invalidating its path.
    second = g.call("/Script/GameplayTags.BlueprintGameplayTagLibrary:EqualEqual_GameplayTag")
    g.link(fields, "Phase", second, "A")
    g.value(second, "B", '(TagName="State.AI.Boss.Phase.Two")')
    speed_gate = g.branch(phase, second)
    movement = g.member("Movement")
    sprint = g.call("/Script/AtlasLocomotionSystemRuntime.AtlasTraversalComponent:SetGait")
    g.link(speed_gate, "then", sprint, "execute")
    g.link(movement, "Movement", sprint, "self")
    g.value(sprint, "NewGait", "Sprint")
    death = g.event("OnNPCDeathStarted")
    death_gate = g.branch(death, authority)
    finish = g.call("/Script/RoguelikeCoreComponents.RoBossEncounterComponent:FinishEncounter")
    g.link(death_gate, "then", finish, "execute")
    g.link(encounter, "Encounter", finish, "self")
    g.value(finish, "Result", "Completed")
    completed = g.branch(finish, finish)
    if with_loot:
        completed = connect_loot_drop(g, completed)
    game_state = g.call("/Script/Engine.GameplayStatics:GetGameState")
    manager = g.call("/Script/AtlasQuestSystemRuntime.AtlasQuestBlueprintLibrary:FindQuestManagerOnActor")
    g.link(game_state, "ReturnValue", manager, "QuestOwner")
    ready = g.valid(completed, manager)
    progress = g.action("MakeAtlasProgressEvent")
    g.value(progress, "EventTag", victory_event.export_text())
    g.value(progress, "TargetAssetId", quest_id.export_text())
    g.value(progress, "Magnitude", "1.0")
    submit = g.call("/Script/AtlasQuestSystemRuntime.AtlasQuestManagerComponent:SubmitProgressEvent")
    g.link(ready, "then", submit, "execute")
    g.link(manager, "ReturnValue", submit, "self")
    g.link(progress, "AtlasProgressEvent", submit, "ProgressEvent")
    description = ("DA_ExampleBossEncounter sets the phase threshold. Update movement from the encounter state after restore. "
                   "Server NPC death closes the encounter once and advances the victory objective.")
    if with_loot:
        description += " Drop only the cached remainder on a live finish. Persist the loot ledger and pickup state together."
    g.graph.add_comment_node(description, unreal.Vector2D(-40, -110), unreal.Vector2D(1800, 100))
    g.compile()


def connect_loot_drop(g, previous):
    loot = g.member("DeathLoot")
    drop = g.call("/Script/AtlasLoot.AtlasInventoryLootContainerComponent:DropLoot")
    g.link(previous, "then", drop, "execute")
    g.link(loot, "DeathLoot", drop, "self")
    g.value(drop, "bIgnoreRemainingAmount", "false")
    return drop


def author_enemy_drop(blueprint):
    g = ExampleGraph(blueprint)
    death = g.event("OnNPCDeathStarted")
    authority = g.call("/Script/Engine.Actor:HasAuthority")
    connect_loot_drop(g, g.branch(death, authority))
    g.compile()


def create_creature(plugin_name, folder, preset, name=""):
    choices = {"ground_biped": unreal.AtlasNPCMovementPreset.GROUND,
               "ground_quadruped": unreal.AtlasNPCMovementPreset.GROUND,
               "flying": unreal.AtlasNPCMovementPreset.FLYING,
               "wall_crawler": unreal.AtlasNPCMovementPreset.WALL_CRAWLER}
    if preset not in choices:
        raise ValueError(f"Unknown enemy preset {preset}")
    tool = importlib.util.spec_from_file_location("_training_rig", Path(__file__).with_name("EnemyTrainingRig.py"))
    rig = importlib.util.module_from_spec(tool)
    tool.loader.exec_module(rig)
    root = Path(unreal.Paths.convert_relative_path_to_full(unreal.PluginBlueprintLibrary.get_plugin_base_dir(plugin_name)))
    source = root / "SourceArt" / name / "SKM_TrainingCreature.glb"
    if name and source.exists():
        raise ValueError(f"Existing creature source will not be overwritten: {source}")
    source.parent.mkdir(parents=True, exist_ok=True)
    rig.write_rig(source, preset)
    task = unreal.AssetImportTask()
    task.filename = str(source)
    task.destination_path = folder + "/Visuals"
    task.automated = True
    task.save = False
    tools = unreal.AssetToolsHelpers.get_asset_tools()
    tools.import_asset_tasks([task])
    assets = list(task.get_objects())
    def imported(cls):
        return next(a for a in assets if isinstance(a, cls))
    mesh = imported(unreal.SkeletalMesh)
    skeleton = imported(unreal.Skeleton)
    clips = {a.get_name().removeprefix("SKM_").removeprefix("TrainingCreature"): a for a in assets if isinstance(a, unreal.AnimSequence)}
    # Keep the imported references together and apply the active project convention before saving.
    rules = unreal.get_default_object(unreal.load_class(None, "/Script/AtlasContentCuratorSystemEditor.AtlasContentSettings")).get_editor_property("DefaultRuleSet")
    naming = rules.get_editor_property("NamingConvention") if rules else None
    if naming:
        renames = []
        for asset in assets:
            suggested = naming.call_method("GetSuggestedNameForAsset", (asset,))
            if suggested:
                parent = asset.get_path_name().rsplit("/", 1)[0]
                renames.append(unreal.AssetRenameData(asset, parent, suggested))
        if renames and not tools.rename_assets(renames):
            raise RuntimeError("Could not apply the project naming rules to the new creature rig.")
    art = task.destination_path
    # Keep the cosmetic surface independent of the editor importer's template materials.
    material = tools.create_asset("M_TrainingColors", art, unreal.Material, unreal.MaterialFactoryNew())
    color = unreal.MaterialEditingLibrary.create_material_expression(material, unreal.MaterialExpressionVertexColor)
    unreal.MaterialEditingLibrary.connect_material_property(color, "RGB", unreal.MaterialProperty.MP_BASE_COLOR)
    material.set_editor_property("used_with_skeletal_mesh", True)
    unreal.MaterialEditingLibrary.recompile_material(material)
    unreal.MaterialEditingLibrary.set_material_instance_parent(imported(unreal.MaterialInstanceConstant), material)
    factory = unreal.AnimBlueprintFactory()
    factory.set_editor_property("target_skeleton", skeleton)
    animation = tools.create_asset("ABP_Creature", art, unreal.AnimBlueprint, factory)
    issues = unreal.AtlasNPCExampleLibrary.build_creature_anim_graph(animation, clips["Idle"], clips["Stride"], clips["Death"])
    if issues is None or issues:
        raise RuntimeError(f"Could not build creature locomotion: {issues}")
    montage_factory = unreal.AnimMontageFactory()
    montage_factory.set_editor_property("target_skeleton", skeleton)
    montage_factory.set_editor_property("source_animation", clips["Strike"])
    strike = tools.create_asset("AM_CreatureStrike", art, unreal.AnimMontage, montage_factory)
    anim = unreal.AnimationLibrary
    anim.add_animation_notify_track(strike, "Combat")
    notify = anim.add_animation_notify_event(strike, "Combat", clips["Strike"].get_play_length() * .5,
                                             unreal.AtlasAnimNotify_EquipmentActionEvent)
    if not notify:
        raise RuntimeError("Could not place the impact marker on the strike montage.")
    key = f"{plugin_name}_{name}" if name else plugin_name
    guard = unreal.AtlasNPCExampleLibrary.create_combat_creature(folder + "/Behavior", key + "_Guard",
                choices[preset], mesh, animation, strike)
    if not guard or guard[1]:
        raise RuntimeError("Could not create combat creature: " + str(guard))
    return assets + [material, animation, strike] + list(guard[0])


def floor_template():
    spec = importlib.util.spec_from_file_location("_entity_floor_recipe", Path(__file__).with_name("CreateFloorModExample.py"))
    floor_recipe = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(floor_recipe)

    return floor_recipe


def entity_folder(kind, name):
    folders = {"Enemy": "Characters/Enemies/ExampleEnemy", "Familiar": "Characters/Familiars/ExampleFamiliar",
               "Boss": "Characters/Bosses/ExampleBoss", "WorldActor": "World/Environment/Props/ExampleActor"}
    folder = folders[kind]
    return folder.rsplit("/", 1)[0] + "/" + name if name else folder


def loot_folder(folder, options):
    return folder if options is None else folder + "/Behavior/Loot"


def entity_plan(plugin_name, name, kind, *, options=None):
    folder = entity_folder(kind, name) + "/"
    paths = []
    if kind == "Enemy":
        rig = folder + "Visuals/SKM_TrainingCreature/"
        paths.append(rig + "Materials/MI_TrainingShell")
        paths.extend(rig + "SkeletalMeshes/" + asset for asset in
                     ("SK_TrainingCreature_Skeleton", "SKM_TrainingCreature", "PA_TrainingCreature_PhysicsAsset",
                      "A_TrainingCreatureIdle", "A_TrainingCreatureStride", "A_TrainingCreatureStrike", "A_TrainingCreatureDeath"))
        paths.extend(folder + "Visuals/" + asset for asset in ("M_TrainingColors", "ABP_Creature", "AM_CreatureStrike"))
    if kind in ("Enemy", "Boss"):
        guard = f"{plugin_name}_{name}_Guard"
        paths.extend(folder + "Behavior/" + asset for asset in
                     ("GA_ExampleGuardAttack", "B_" + guard, "NPC_" + guard, "ST_" + guard))
    paths.append(folder + "B_Example" + kind)
    inventory = []
    if kind in ("Enemy", "Boss"):
        if options is None or "BonusLoot" in options:
            target = loot_folder(folder.rstrip("/"), options)
            paths.extend(target + "/" + asset for asset in ("DA_ExampleDrop", "DA_EntityInventoryContent"))
            inventory.append(len(paths) - 1)
        if kind == "Enemy":
            paths.append(folder + "DA_ExampleEnemy")
            return dict(assets=paths, inventory=inventory,
                        source_files=[f"SourceArt/{name}/SKM_TrainingCreature.glb"])
        paths.append(folder + "DA_ExampleBossEncounter")
    floor = floor_template()
    if kind == "Boss" or floor.wants_test_floor(options):
        # A boss always needs its victory quest. Ordinary test floors need no quest.
        paths.extend(floor.plan_addition(plugin_name, name, options=None if kind == "Boss" else options)["assets"])
    return dict(assets=paths, inventory=inventory)


def entity_actions(feature, assets, content_id, kind, preset=None):
    if kind == "Enemy":
        action = unreal.new_object(unreal.LeGameFeatureAction_AddEnemyContent, outer=feature)
        entry = unreal.LeEnemyArchetypeContribution()
        entry.set_editor_property("definition", assets[-1])
        action.set_editor_property("entries", [entry])
        return [action]
    if len(assets) == 1:
        return []  # Standalone actor, ready to place on the modder's own floor.
    floor = floor_template()
    placement = floor.placement((preset or "all_boss_tiers") if kind == "Boss" else "endless")
    return [floor.floor_action(feature, assets, placement, content_id + ".floor")]


def draft_entity(plugin_name, content_id, kind, preset=None, name="", *, options=None):
    if kind not in ("Enemy", "Familiar", "Boss", "WorldActor"):
        raise RuntimeError("Unknown entity starter: " + kind)
    if preset is None:
        preset = "all_boss_tiers" if kind == "Boss" else "ground_biped"
    if kind == "Enemy":
        descriptor = Path(__file__).resolve().parents[2] / "ElevatorCore.uplugin"
        recipes = json.loads(descriptor.read_text(encoding="utf-8-sig"))["AtlasModTemplates"]["Templates"]
        choices = next(recipe["StarterPresets"] for recipe in recipes if recipe["Id"] == "ElevatorCore.Enemy")
        labels = {choice["Id"]: choice["Label"] for choice in choices}
        # These labels were also the public keys in earlier SDKs.
        legacy = {"Ground Stalker (Biped)": "ground_biped", "Ground Beast (Quadruped)": "ground_quadruped",
                  "Flying Hunter": "flying", "Wall Crawler": "wall_crawler"}
        preset = legacy.get(preset, preset)
        if preset not in labels:
            raise ValueError(f"Unknown enemy preset {preset}")
    key = f"{plugin_name}_{name}" if name else plugin_name
    folder = "/" + plugin_name + "/" + entity_folder(kind, name)
    if unreal.EditorAssetLibrary.does_directory_exist(folder):
        raise RuntimeError("Entity starter refuses an existing destination: " + folder)
    tools = unreal.AssetToolsHelpers.get_asset_tools()
    assets = []
    parent = unreal.Actor
    if kind in ("Enemy", "Boss"):
        if kind == "Enemy":
            assets.extend(create_creature(plugin_name, folder, preset, name))
        else:
            examples = unreal.AtlasNPCExampleLibrary.create_combat_guard(folder + "/Behavior", key + "_Guard")
            if not examples or examples[1]:
                raise RuntimeError("Combat guard authoring failed: " + str(examples))
            assets.extend(examples[0])
        parent = next(a for a in assets if a.get_name() == "B_" + key + "_Guard").generated_class()
    factory = unreal.BlueprintFactory()
    factory.set_editor_property("parent_class", parent)
    actor = tools.create_asset("B_Example" + kind, folder, unreal.Blueprint, factory)
    if actor is None:
        raise RuntimeError("Could not create the public actor Blueprint.")
    assets.append(actor)
    sub = unreal.get_engine_subsystem(unreal.SubobjectDataSubsystem)
    lib = unreal.SubobjectDataBlueprintFunctionLibrary

    def component(bp, cls, name):
        handles = sub.k2_gather_subobject_data_for_blueprint(bp)
        handle, error = sub.add_new_subobject(unreal.AddNewSubobjectParams(
            parent_handle=handles[0], new_class=cls, blueprint_context=bp))
        if str(error):
            raise RuntimeError(str(error))
        sub.rename_subobject(handle, name)
        return handle, lib.get_object_for_blueprint(lib.get_data(handle), bp)

    if kind not in ("Enemy", "Boss"):
        root, marker = component(actor, unreal.StaticMeshComponent, "ExampleBody")
        handles = sub.k2_gather_subobject_data_for_blueprint(actor)
        if not sub.make_new_scene_root(handles[0], root, actor):
            raise RuntimeError("Could not create the actor's public scene root.")
        marker.set_editor_property("static_mesh", unreal.load_asset("/Engine/BasicShapes/Cube"))
        marker.set_editor_property("relative_scale3d", unreal.Vector(0.6, 0.6, 1.2))
        marker.set_editor_property("mobility", unreal.ComponentMobility.MOVABLE)
        marker.set_collision_enabled(unreal.CollisionEnabled.NO_COLLISION)
    definition = None
    inventory_content = None
    with_loot = kind in ("Enemy", "Boss") and (options is None or "BonusLoot" in options)
    if with_loot:
        item_factory = unreal.DataAssetFactory()
        item_factory.set_editor_property("data_asset_class", unreal.AtlasInventoryItemDefinition)
        target = loot_folder(folder, options)
        item = tools.create_asset("DA_ExampleDrop", target, unreal.AtlasInventoryItemDefinition, item_factory)
        if not item:
            raise RuntimeError("Could not create the mod-owned drop item.")
        item.set_editor_property("display_name", "Example boss trophy" if kind == "Boss" else "Example enemy drop")
        world_fragment = unreal.new_object(unreal.load_class(None, "/Script/AtlasInventorySystemRuntime.InventoryFragment_WorldActor"), outer=item)
        world_fragment.set_editor_property("static_mesh", unreal.load_asset("/Engine/BasicShapes/Cube"))
        world_fragment.set_editor_property("pickup_display_name", item.get_editor_property("display_name"))
        item.set_editor_property("fragments", [world_fragment])
        item_factory.set_editor_property("data_asset_class", unreal.AtlasInventoryContentSet)
        inventory_content = tools.create_asset("DA_EntityInventoryContent", target, unreal.AtlasInventoryContentSet, item_factory)
        inventory_content.set_editor_property("content_id", content_id + ".drops")
        inventory_content.set_editor_property("items", [item])
        assets.extend([item, inventory_content])
        _, loot = component(actor, unreal.AtlasInventoryLootContainerComponent, "DeathLoot")
        rule = unreal.new_object(unreal.AtlasLootRule_FixedAsset, outer=loot)
        rule.set_editor_property("reference_mode", unreal.AtlasAssetReferenceMode.SOFT_ASSET)
        rule.set_editor_property("asset", item)
        table = unreal.new_object(unreal.AtlasLootRule_All, outer=loot)
        table.set_editor_property("children", [rule])
        loot.set_editor_property("inline_root_rule", table)
        loot.set_editor_property("spawn_definition_class", unreal.AtlasInventoryWorldCollectable)
    if kind in ("Enemy", "Boss"):
        _, save = component(actor, unreal.AtlasSavableComponent, "SaveState")
        save.set_editor_property("persistence_group", "KLETKA.Run.World")
        # Existing combat owner restores living health without damage/death events;
        # dead actors become save tombstones instead of respawning with fresh loot.
        component(actor, unreal.AtlasHealthSaveComponent, "HealthState")
    if kind == "Enemy":
        factory = unreal.DataAssetFactory()
        factory.set_editor_property("data_asset_class", unreal.LeEnemyArchetypeDefinition)
        definition = tools.create_asset("DA_ExampleEnemy", folder, unreal.LeEnemyArchetypeDefinition, factory)
        if definition is None:
            raise RuntimeError("Could not create the enemy definition.")
        definition.set_editor_property("display_name", labels[preset])
        definition.set_editor_property("display_description", "A hostile creature with editable movement, perception, animation and a montage-driven melee strike.")
        _, identity = component(actor, unreal.LeEnemyArchetypeComponent, "EnemyIdentity")
        identity.set_editor_property("archetype_definition", definition)
        assets.append(definition)
    elif kind == "Familiar":
        component(actor, unreal.RoFamiliarComponent, "Familiar")
        _, save = component(actor, unreal.AtlasSavableComponent, "SaveState")
        save.set_editor_property("persistence_group", "KLETKA.Run.World")
        _, trigger = component(actor, unreal.SphereComponent, "ClaimRange")
        trigger.set_sphere_radius(220.0)
        trigger.set_collision_enabled(unreal.CollisionEnabled.QUERY_ONLY)
        trigger.set_collision_response_to_all_channels(unreal.CollisionResponseType.ECR_IGNORE)
        trigger.set_collision_response_to_channel(unreal.CollisionChannel.ECC_PAWN, unreal.CollisionResponseType.ECR_OVERLAP)
        trigger.set_editor_property("generate_overlap_events", True)
    elif kind == "Boss":
        _, encounter = component(actor, unreal.RoBossEncounterComponent, "Encounter")
        factory = unreal.DataAssetFactory()
        factory.set_editor_property("data_asset_class", unreal.RoBossEncounterDefinition)
        rules = tools.create_asset("DA_ExampleBossEncounter", folder, unreal.RoBossEncounterDefinition, factory)
        if not rules:
            raise RuntimeError("Could not create boss encounter definition.")
        rules.set_editor_property("definition_id", content_id + ".boss.encounter")
        first = unreal.RoBossPhaseDefinition()
        if not first.import_text('(Phase=(TagName="State.AI.Boss.Phase.One"),Transitions=((Signal=(TagName="Event.Boss.Input.HealthFraction"),Comparison=AtMost,Threshold=0.5,TargetPhase=(TagName="State.AI.Boss.Phase.Two"))))'):
            raise RuntimeError("Could not author initial boss phase.")
        second = unreal.RoBossPhaseDefinition()
        if not second.import_text('(Phase=(TagName="State.AI.Boss.Phase.Two"))'):
            raise RuntimeError("Could not author second boss phase.")
        rules.set_editor_property("initial_phase", first.get_editor_property("phase"))
        rules.set_editor_property("phases", [first, second])
        encounter.set_editor_property("definition", rules)
        assets.append(rules)
    if not unreal.BlueprintEditorLibrary.compile_blueprint(actor):
        raise RuntimeError("Entity Blueprint does not compile.")
    if kind == "Familiar":
        author_familiar(actor)
    elif kind == "Enemy" and with_loot:
        author_enemy_drop(actor)
    defaults = unreal.get_default_object(actor.generated_class())
    defaults.set_editor_property("replicates", True)
    defaults.set_editor_property("replicate_movement", True)
    if definition is not None:
        definition.set_editor_property("pawn_class", actor.generated_class())

    # Reuse the same tested floor recipe as the ordinary floor template. Customize its anchor
    # before the isolated map is created, so no editor-world switch or repair resave is needed.
    floor_recipe = floor_template()
    def create_map(path, unused_anchor_class):
        anchor = unreal.load_asset(path.rsplit("/", 1)[0] + "/B_FloorLayout")
        _, point = component(anchor, unreal.AtlasActorPlacementComponent, "ExamplePlacement")
        point.set_editor_property("default_actor_class", actor.generated_class())
        # This specific actor reports the arena's victory. Independent additions remain available.
        point.set_editor_property("required_for_progress", kind == "Boss")
        point.set_editor_property("allow_replacement", kind != "Boss")
        point.set_editor_property("allow_removal", kind != "Boss")
        point.set_editor_property("allow_additions", True)
        if not unreal.BlueprintEditorLibrary.compile_blueprint(anchor):
            raise RuntimeError("Floor placement Blueprint does not compile.")
        cdo = unreal.get_default_object(anchor.generated_class())
        cdo.set_editor_property("replicates", True)
        cdo.set_editor_property("always_relevant", True)
        return unreal.LeFloorModAuthoringLibrary.create_example_floor_map(path, anchor.generated_class())

    floor_preset = preset if kind == "Boss" else "endless"
    if kind == "Enemy" or (kind != "Boss" and not floor_recipe.wants_test_floor(options)):
        if name:
            return assets
        return assets, {"assets": []}, inventory_content, definition
    floor_options = None if kind == "Boss" else options
    if name:
        drafts = floor_recipe.draft_addition(plugin_name, name, content_id, create_map, floor_preset, options=floor_options)
        if kind == "Boss":
            quest = drafts[1]
    else:
        result = floor_recipe.populate_template(plugin_name, content_id, floor_preset, _create_map=create_map, options=floor_options)
        if kind == "Boss":
            quest_name = floor_recipe.quest_asset_name(plugin_name)
            quest = unreal.load_asset("/" + plugin_name + "/World/Floors/Regular/ExampleFloor/" + quest_name)
    if kind == "Boss":
        victory_event = unreal.GameplayTag()
        if not victory_event.import_text('(TagName="Quest.Event.Example.BossDefeated")') or not unreal.GameplayTagLibrary.is_gameplay_tag_valid(victory_event):
            raise RuntimeError("The boss arena's progress event is not registered.")
        authoring = unreal.get_default_object(unreal.load_class(None, "/Script/AtlasContentEditor.AtlasPlaygroundAuthoringLibrary"))
        configured = authoring.call_method("AddPlaygroundQuestObjective", (quest, victory_event,
            "Defeat the arena boss: {Current}/{Target}", "DefeatArenaBoss", True))
        failure = configured[-1] if isinstance(configured, tuple) else configured
        if str(failure):
            raise RuntimeError("Could not configure the arena objective: " + str(failure))
        quest_defaults = unreal.get_default_object(quest.generated_class())
        quest_defaults.set_editor_property("display_name", "Defeat the arena boss")
        quest_defaults.set_editor_property("description", "Defeat the boss on this floor.")
        quest_defaults.set_editor_property("contributor_scope", unreal.AtlasContributorScope.SESSION)
        if not unreal.BlueprintEditorLibrary.compile_blueprint(quest):
            raise RuntimeError("The boss arena quest does not compile.")
        quest_id = unreal.PrimaryAssetId()
        if not quest_id.import_text("AtlasQuestDefinition:" + quest.get_name()):
            raise RuntimeError("Invalid boss arena quest identity.")
        author_boss(actor, quest_id, victory_event, with_loot=with_loot)
        if not name:
            assets.append(quest)
    if name:
        return [*assets, *drafts]
    return assets, result, inventory_content, definition


def populate_entity(plugin_name, content_id, kind, preset=None, *, options=None):
    assets, result, inventory_content, definition = draft_entity(plugin_name, content_id, kind, preset, options=options)
    feature = unreal.load_asset("/" + plugin_name + "/" + plugin_name)
    if not feature and kind == "Enemy":
        factory = unreal.DataAssetFactory()
        factory.set_editor_property("data_asset_class", unreal.GameFeatureData)
        feature = unreal.AssetToolsHelpers.get_asset_tools().create_asset(plugin_name, "/" + plugin_name, unreal.GameFeatureData, factory)
    if inventory_content is not None:
        inventory_action = unreal.new_object(unreal.AtlasGameFeatureAction_AddInventoryContent, outer=feature)
        inventory_action.set_editor_property("content", inventory_content)
        feature.set_editor_property("actions", list(feature.get_editor_property("actions")) + [inventory_action])
    if definition is not None:
        action = unreal.new_object(unreal.LeGameFeatureAction_AddEnemyContent, outer=feature)
        entry = unreal.LeEnemyArchetypeContribution()
        entry.set_editor_property("definition", definition)
        action.set_editor_property("entries", [entry])
        feature.set_editor_property("actions", list(feature.get_editor_property("actions")) + [action])
    for asset in assets + [feature]:
        if not unreal.EditorAssetLibrary.save_loaded_asset(asset, only_if_is_dirty=False):
            raise RuntimeError("Could not save " + asset.get_path_name())
    result["entity_kind"] = kind
    result["entity_assets"] = [asset.get_path_name() for asset in assets]
    result["assets"] = list(dict.fromkeys(result["assets"] + result["entity_assets"] + [feature.get_path_name()]))
    return result
