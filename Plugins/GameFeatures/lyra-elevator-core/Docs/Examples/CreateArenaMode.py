# Copyright Callback LLP. All Rights Reserved.
"""Playable standalone mode with its own launch card, rules and seeded layout."""
from pathlib import Path
import runpy

import unreal as u


def new_blueprint(folder, name, parent):
    factory = u.BlueprintFactory()
    factory.set_editor_property("parent_class", parent)
    bp = u.AssetToolsHelpers.get_asset_tools().create_asset(name, folder, u.Blueprint, factory)
    if not bp:
        raise RuntimeError("Could not create " + folder + "/" + name)
    return bp


def mesh_component(bp, component_class, name, shape):
    sub = u.get_engine_subsystem(u.SubobjectDataSubsystem)
    root = sub.k2_gather_subobject_data_for_blueprint(bp)[0]
    handle, error = sub.add_new_subobject(u.AddNewSubobjectParams(
        parent_handle=root, new_class=component_class, blueprint_context=bp))
    if str(error):
        raise RuntimeError(str(error))
    sub.rename_subobject(handle, name)
    lib = u.SubobjectDataBlueprintFunctionLibrary
    component = lib.get_object_for_blueprint(lib.get_data(handle), bp)
    component.set_static_mesh(u.load_asset("/Engine/BasicShapes/" + shape))
    return component


def finish_graph(bp, positions):
    for node, x, y in positions:
        u.BlueprintEditorLibrary.set_node_pos(node, u.IntPoint(x, y))
    helper = u.get_default_object(u.load_class(None, "/Script/AtlasContentEditor.AtlasPlaygroundAuthoringLibrary"))
    fixed = helper.call_method("EnsureExampleNodeIds", (bp,))
    if fixed is None or fixed[-1] or not u.BlueprintEditorLibrary.compile_blueprint(bp):
        raise RuntimeError("Could not compile " + bp.get_path_name())


def build_layout(folder, graph_writer):
    bp = new_blueprint(folder, "B_ModeLayout", u.Actor)
    editor = u.BlueprintEditorLibrary
    obstacles = mesh_component(bp, u.InstancedStaticMeshComponent, "Barriers", "Cube")
    obstacles.set_collision_profile_name("BlockAll")
    if not editor.add_member_variable(bp, "LayoutSeed", editor.get_basic_type_by_name("int")):
        raise RuntimeError("Could not create the layout seed")
    editor.set_blueprint_variable_instance_editable(bp, "LayoutSeed", True)
    editor.set_blueprint_variable_category(bp, "LayoutSeed", "Generation")
    if not editor.compile_blueprint(bp):
        raise RuntimeError("Could not compile the layout components and seed")
    g = graph_writer(bp)
    begin = g.event("ReceiveBeginPlay")
    macro = editor.find_graph(u.load_asset("/Engine/EditorBlueprintResources/StandardMacros"), "ForLoop")
    loop = g.graph.add_macro_node(macro.get_path_name())
    g.value(loop, "FirstIndex", 1)
    g.value(loop, "LastIndex", 6)
    g.link(begin, "then", loop, "execute")
    seed = g.member("LayoutSeed")
    mix = g.call("/Script/Engine.KismetMathLibrary:Add_IntInt")
    g.link(seed, "LayoutSeed", mix, "A")
    g.link(loop, "Index", mix, "B")
    stream = g.call("/Script/Engine.KismetMathLibrary:MakeRandomStream")
    g.link(mix, "ReturnValue", stream, "InitialSeed")
    lane = g.call("/Script/Engine.KismetMathLibrary:RandomIntegerInRangeFromStream")
    g.link(stream, "ReturnValue", lane, "Stream")
    g.value(lane, "Min", -240)
    g.value(lane, "Max", 240)
    distance = g.call("/Script/Engine.KismetMathLibrary:Multiply_IntInt")
    g.link(loop, "Index", distance, "A")
    g.value(distance, "B", 180)
    position = g.call("/Script/Engine.KismetMathLibrary:MakeVector")
    g.link(distance, "ReturnValue", position, "X")
    g.link(lane, "ReturnValue", position, "Y")
    g.value(position, "Z", 50)
    transform = g.call("/Script/Engine.KismetMathLibrary:MakeTransform")
    g.link(position, "ReturnValue", transform, "Location")
    g.value(transform, "Scale", "0.5,2.4,1.0")
    component = g.member("Barriers")
    add = g.call("/Script/Engine.InstancedStaticMeshComponent:AddInstance")
    g.link(loop, "LoopBody", add, "execute")
    g.link(component, "Barriers", add, "self")
    g.link(transform, "ReturnValue", add, "InstanceTransform")
    g.graph.add_comment_node("Place one barrier per row when this arena starts", u.Vector2D(-25, -108), u.Vector2D(2100, 100))
    g.graph.add_comment_node("Derive each lane from the layout seed and row index", u.Vector2D(210, 390), u.Vector2D(1080, 400))
    finish_graph(bp, [(begin, 0, 0), (loop, 240, 0), (seed, 240, 560), (mix, 550, 455),
                      (stream, 780, 455), (lane, 1040, 455), (distance, 800, 215),
                      (position, 1320, 250), (transform, 1580, 220), (component, 1580, 40), (add, 1850, 0)])
    u.get_default_object(bp.generated_class()).set_editor_property("LayoutSeed", 37)
    return bp


def build_rules(folder, graph_writer):
    bp = new_blueprint(folder, "B_ModeRules", u.TriggerBox)
    beacon = mesh_component(bp, u.StaticMeshComponent, "FinishBeacon", "Sphere")
    beacon.set_collision_profile_name("NoCollision")
    beacon.set_editor_property("relative_scale3d", u.Vector(0.7, 0.7, 0.7))
    g = graph_writer(bp)
    overlap = g.event("ReceiveActorBeginOverlap")
    authority = g.call("/Script/Engine.Actor:HasAuthority")
    server = g.branch(overlap, authority)
    cast = g.action("CastToPawn")
    g.link(server, "then", cast, "execute")
    g.link(overlap, "OtherActor", cast, "Object")
    player = g.call("/Script/Engine.Pawn:IsPlayerControlled")
    g.link(cast, "AsPawn", player, "self")
    reached = g.branch(cast, player)
    finish = g.call("/Script/Engine.Actor:K2_DestroyActor")
    g.link(reached, "then", finish, "execute")
    g.graph.add_comment_node("Complete the course when a player reaches the beacon", u.Vector2D(-25, -108), u.Vector2D(1690, 100))
    finish_graph(bp, [(overlap, 0, 0), (authority, 20, 200), (server, 300, 0), (cast, 580, 0),
                      (player, 870, 180), (reached, 1140, 0), (finish, 1400, 0)])
    defaults = u.get_default_object(bp.generated_class())
    defaults.set_editor_property("replicates", True)
    defaults.set_editor_property("hidden", False)
    return bp


def plan_addition(plugin_name, name, *, options=None):
    key = f"{plugin_name}_{name}"
    folder = f"Experiences/Modes/{name}/"
    gameplay = "" if options is None else "Gameplay/"
    names = [gameplay + "B_ModePilot", "DA_" + key, "PACK_" + key, "L_" + key, "Launch_" + key,
             gameplay + "B_ArenaGameMode"]
    if options is None or "Obstacles" in options:
        names.append(gameplay + "B_ModeLayout")
    names.append(gameplay + "B_ModeRules")
    return dict(assets=[folder + value for value in names], preload=[0],
                scans=[(1, "AtlasGameplayExperience", "AtlasGameplayExperienceDefinition"),
                       (2, "AtlasGameplayExperiencePack"),
                       (4, "AtlasGameplayExperienceLaunch", "AtlasGameplayExperienceLaunchDefinition")])


def draft_addition(plugin_name, name, content_id, *, options=None):
    return build_mode(plugin_name, content_id, name, options=options)


def populate_template(plugin_name, content_id, *, options=None):
    return build_mode(plugin_name, content_id, "", options=options)


def build_mode(plugin_name, content_id, addition, *, options=None):
    name = addition or "Arena"
    project = Path(u.Paths.convert_relative_path_to_full(u.Paths.project_dir()))
    folder = f"/{plugin_name}/Experiences/Modes/{name}"
    if options is not None:
        folder += "/Gameplay"
    pilot = new_blueprint(folder, "B_ModePilot", u.DefaultPawn)
    if not u.BlueprintEditorLibrary.compile_blueprint(pilot) or (not addition and not u.EditorAssetLibrary.save_loaded_asset(pilot, False)):
        raise RuntimeError("Could not save the mode's flying pawn")
    authoring = runpy.run_path(str(project / "Source/AtlasGame/Framework/AtlasContent/AtlasContentEditor/Resources/atlas_authoring.py"))["Authoring"]
    mode = authoring(dict(operation="create", recipe="ExperienceVariant", name=name,
                          feature=f"/{plugin_name}/{plugin_name}",
                          pawn_class=pilot.generated_class().get_path_name(),
                          base_experience="/Game/AtlasExamples/Playground/DA_PlaygroundExperience"))
    if addition:
        # Keep the outer operation responsible for journalling and merging scan entries.
        mode.preflight()
        mode.draft_experience()
        assets = [pilot, *mode.assets]
        world, launch = assets[3:5]
    else:
        result = mode.run()
        if not result["success"]:
            raise RuntimeError("Could not create the mode: " + str(result["messages"]))
        result["assets"].append(pilot.get_path_name())
        world = next((u.load_asset(path) for path in result["assets"] if path.rsplit("/", 1)[-1].startswith("L_")), None)
        if not isinstance(world, u.World):
            raise RuntimeError("Could not find the mode entry map")
        launch = next(u.load_asset(path) for path in result["assets"] if path.rsplit("/", 1)[-1].startswith("Launch_"))
    mode_assets = []
    game_mode = new_blueprint(folder, "B_ArenaGameMode", u.AtlasGameplayGameModeBase)
    if not u.BlueprintEditorLibrary.compile_blueprint(game_mode):
        raise RuntimeError("Could not compile the mode's GameMode")
    u.get_default_object(game_mode.generated_class()).set_editor_property("default_pawn_class", pilot.generated_class())
    if not addition and not u.EditorAssetLibrary.save_loaded_asset(game_mode, False):
        raise RuntimeError("Could not save the mode's GameMode")
    mode_assets.append(game_mode)
    settings = world.get_world_settings()
    settings.set_editor_property("default_game_mode", game_mode.generated_class())
    settings.set_editor_property("default_experience_id", launch.get_editor_property("gameplay_experience_id"))
    graph_writer = runpy.run_path(str(Path(__file__).with_name("EntityModStarter.py")))["ExampleGraph"]
    actors = []
    if options is None or "Obstacles" in options:
        actors.append((build_layout(folder, graph_writer), u.Vector(0, 0, 0)))
    actors.append((build_rules(folder, graph_writer), u.Vector(1320, 0, 75)))
    for bp, location in actors:
        if not addition and not u.EditorAssetLibrary.save_loaded_asset(bp, False):
            raise RuntimeError("Could not save " + bp.get_path_name())
        if not u.AtlasContentAuthoringOptions.place_mode_actor(world, bp.generated_class(), location):
            raise RuntimeError("Could not place " + bp.get_path_name() + " into " + world.get_path_name())
        mode_assets.append(bp)
    if addition:
        return [*assets, *mode_assets]
    result["assets"].extend(asset.get_path_name() for asset in mode_assets)
    if not u.AtlasContentAuthoringOptions.save_mode_entry_map(world):
        raise RuntimeError("Could not save the mode entry map")
    return {"plugin": plugin_name, "id": content_id, "assets": result["assets"]}
