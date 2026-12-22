# Copyright Callback LLP. All Rights Reserved.
"""Run with the generated ModKit's Python editor commandlet; see Docs/Authoring/index.html in the project.

Creates new content only. Existing destinations are rejected by the owner tools.
Change the default plugin/content names for your mod; do not regenerate shipped identities.
"""
import json
from pathlib import Path
import unreal


def create_example(plugin_name="AtlasInventoryExample", content_id="atlas.inventory.example"):
    request = unreal.AMSNewModRequest()
    identity = unreal.AMSModAuthoringIdentity()
    identity.set_editor_property("template", unreal.AMSModTemplate.GAMEPLAY_GAME_FEATURE)
    identity.set_editor_property("content_id", content_id)
    identity.set_editor_property("plugin_name", plugin_name)
    identity.set_editor_property("required_plugin_names", ["AtlasInventorySystem"])
    request.set_editor_property("identity", identity)
    presentation = unreal.AMSModAuthoringPresentation()
    presentation.set_editor_property("author", "Atlas Inventory example")
    request.set_editor_property("presentation", presentation)
    result = unreal.AMSModAuthoringBlueprintLibrary.create_mod_from_template(request)
    if result is None or not result.get_editor_property("success"):
        raise RuntimeError("Mod Wizard rejected the destination; inspect its validation messages.")

    created = populate_template(plugin_name, content_id)
    created.update(root=result.get_editor_property("mod_root"), manifest=result.get_editor_property("manifest_path"))
    return created


class CraftGraph:
    """Write editable Blueprint functions using only public runtime nodes."""
    def __init__(self, bp, function=None, event="K2_ActivateAbilityFromEvent"):
        self.editor = unreal.BlueprintEditorLibrary
        self.pins = unreal.BlueprintGraphPin
        if function:
            graph = self.editor.add_function_override(bp, function)
            self.graph = unreal.BlueprintGraphEditor.get_graph_editor(graph)
            nodes = self.graph.list_all_nodes()
            self.entry = next(n for n in nodes if n.get_class().get_name() == "K2Node_FunctionEntry")
            self.result = next(n for n in nodes if n.get_class().get_name() == "K2Node_FunctionResult")
            self.graph.remove_nodes([n for n in nodes if n not in (self.entry, self.result)])
        else:
            self.graph = unreal.BlueprintGraphEditor.get_graph_editor_by_name(bp, "EventGraph")
            self.entry = self.editor.add_event_override(bp, event, unreal.IntPoint(0, 0))

    def pin(self, node, name):
        pins = self.editor.list_all_pins(node)
        for pin in pins:
            if str(self.pins.get_pin_name(pin)) == name:
                return pin
        raise RuntimeError(f"{node.get_name()}: missing {name}; pins: {[str(self.pins.get_pin_name(p)) for p in pins]}")

    def link(self, source, output, target, key):
        if not self.pins.try_create_connection(self.pin(source, output), self.pin(target, key)):
            raise RuntimeError(f"Could not connect {source.get_name()}.{output} to {target.get_name()}.{key}")

    def value(self, node, key, value):
        if not self.pins.set_pin_value(self.pin(node, key), value):
            raise RuntimeError(f"Could not set {node.get_name()}.{key} to {value}")

    def call(self, name):
        node = self.graph.add_call_function_node("/Script/" + name)
        if not node:
            raise RuntimeError("Unavailable Blueprint function " + name)
        return node

    def action(self, name):
        choices = [str(n) for n in self.graph.list_available_nodes([]) if str(n).split("|")[-1].casefold() == name.casefold()]
        if len(choices) != 1:
            raise RuntimeError("Unavailable Blueprint node " + name)
        return self.graph.create_node_from_name(choices[0], unreal.Vector2D(0, 0), [])

    def backpack(self, actor, output):
        lookup = self.call("AtlasInventorySystemRuntime.AtlasInventoryBlueprintLibrary:GetContainerComponentFromActor")
        self.link(actor, output, lookup, "Actor")
        self.value(lookup, "ContainerClass", unreal.AtlasMainInventoryContainerComponent.static_class().get_path_name())
        return lookup

    def finish(self, bp):
        for i, node in enumerate(self.graph.list_all_nodes()):
            self.editor.set_node_pos(node, unreal.IntPoint((i % 5) * 360, (i // 5) * 245))
        if not self.editor.compile_blueprint(bp):
            raise RuntimeError("Workbench Blueprint did not compile: " + bp.get_path_name())


def create_workbench(folder, plugin_name, station, recipe, *, label="Craft example item"):
    tools = unreal.AssetToolsHelpers.get_asset_tools()
    def blueprint(name, parent):
        factory = unreal.BlueprintFactory()
        factory.set_editor_property("parent_class", parent)
        bp = tools.create_asset(name, folder, unreal.Blueprint, factory)
        if not bp:
            raise RuntimeError("Could not create " + folder + "/" + name)
        return bp

    policy = blueprint("BP_WorkbenchPolicy", unreal.AtlasCraftingRequestPolicy)
    g = CraftGraph(policy, "FindRequesterIdentity")
    pawn = g.action("CastToPawn")
    g.link(g.entry, "then", pawn, "execute")
    g.link(g.entry, "RequesterActor", pawn, "Object")
    player = g.call("Engine.Pawn:IsPlayerControlled")
    g.link(pawn, "AsPawn", player, "self")
    owner = g.call("Engine.ActorComponent:GetOwner")
    g.link(g.entry, "Station", owner, "self")
    distance = g.call("Engine.Actor:GetDistanceTo")
    g.link(pawn, "AsPawn", distance, "self")
    g.link(owner, "ReturnValue", distance, "OtherActor")
    close = g.call("Engine.KismetMathLibrary:LessEqual_DoubleDouble")
    g.link(distance, "ReturnValue", close, "A")
    g.value(close, "B", "350")
    allowed = g.call("Engine.KismetMathLibrary:BooleanAND")
    g.link(close, "ReturnValue", allowed, "A")
    g.link(player, "ReturnValue", allowed, "B")
    controller = g.call("Engine.Pawn:GetController")
    g.link(pawn, "AsPawn", controller, "self")
    identity = g.call("Engine.KismetSystemLibrary:GetPathName")
    g.link(controller, "ReturnValue", identity, "Object")
    g.link(identity, "ReturnValue", g.result, "OutOwnerId")
    g.link(allowed, "ReturnValue", g.result, "ReturnValue")
    g.link(pawn, "then", g.result, "execute")
    g.finish(policy)

    g = CraftGraph(policy, "CanStartJob")
    backpack = g.backpack(g.entry, "RequesterActor")
    matches = []
    for key in ("SourceContainer", "OutputContainer", "Recipe"):
        eq = g.call("Engine.KismetMathLibrary:EqualEqual_ObjectObject")
        g.link(g.entry, key, eq, "A")
        if key == "Recipe":
            g.value(eq, "B", recipe.get_path_name())
        else:
            g.link(backpack, "ReturnValue", eq, "B")
        matches.append(eq)
    valid = g.call("Engine.KismetSystemLibrary:IsValid")
    g.link(backpack, "ReturnValue", valid, "Object")
    for test in matches:
        both = g.call("Engine.KismetMathLibrary:BooleanAND")
        g.link(valid, "ReturnValue", both, "A")
        g.link(test, "ReturnValue", both, "B")
        valid = both
    g.link(g.entry, "then", g.result, "execute")
    g.link(valid, "ReturnValue", g.result, "ReturnValue")
    g.finish(policy)

    ability = blueprint("GA_WorkbenchCraft", unreal.AtlasGameplayAbility_Interaction)
    defaults = unreal.get_default_object(ability.generated_class())
    defaults.set_editor_property("net_execution_policy", unreal.GameplayAbilityNetExecutionPolicy.SERVER_ONLY)
    g = CraftGraph(ability)
    pawn = g.call("GameplayAbilities.GameplayAbility:GetAvatarActorFromActorInfo")
    backpack = g.backpack(pawn, "ReturnValue")
    target = g.call("AtlasInteraction.AtlasGameplayAbility_Interaction:GetCurrentInteractionTarget")
    owner = g.call("Engine.ActorComponent:GetOwner")
    g.link(target, "ReturnValue", owner, "self")
    component = g.call("Engine.Actor:GetComponentByClass")
    g.link(owner, "ReturnValue", component, "self")
    g.value(component, "ComponentClass", unreal.AtlasCraftingStationComponent.static_class().get_path_name())
    submit = g.call("AtlasInventorySystemRuntime.AtlasCraftingStationComponent:SubmitCraft")
    g.link(component, "ReturnValue", submit, "self")
    g.link(pawn, "ReturnValue", submit, "RequesterActor")
    g.link(backpack, "ReturnValue", submit, "SourceContainer")
    g.link(backpack, "ReturnValue", submit, "OptionalOutputContainer")
    g.value(submit, "Recipe", recipe.get_path_name())
    previous, route = g.entry, "then"
    failure = g.call("AtlasInteraction.AtlasGameplayAbility_Interaction:FailInteraction")
    reason = g.call("Engine.KismetTextLibrary:Conv_StringToText")
    g.value(reason, "InString", "Move closer to the workbench with an ingredient in your backpack.")
    g.link(reason, "ReturnValue", failure, "FailureReason")
    for value in (pawn, target, backpack, component):
        valid = g.call("Engine.KismetSystemLibrary:IsValid")
        g.link(value, "ReturnValue", valid, "Object")
        guard = g.graph.add_branch_node()
        g.link(previous, route, guard, "execute")
        g.link(valid, "ReturnValue", guard, "Condition")
        g.link(guard, "else", failure, "execute")
        previous, route = guard, "then"
    g.link(previous, route, submit, "execute")
    outcome = g.action("BreakAtlasCraftingSubmissionReceipt")
    g.link(submit, "ReturnValue", outcome, "AtlasCraftingSubmissionReceipt")
    branch = g.graph.add_branch_node()
    g.link(submit, "then", branch, "execute")
    g.link(outcome, "bAccepted", branch, "Condition")
    done = g.call("AtlasInteraction.AtlasGameplayAbility_Interaction:CompleteInteractionSuccessfully")
    g.link(branch, "then", done, "execute")
    g.link(branch, "else", failure, "execute")
    end = g.call("GameplayAbilities.GameplayAbility:K2_EndAbility")
    g.link(done, "then", end, "execute")
    g.link(failure, "then", end, "execute")
    g.finish(ability)

    def data(prefix, cls):
        factory = unreal.DataAssetFactory()
        factory.set_editor_property("data_asset_class", cls)
        return tools.create_asset(prefix + "_" + plugin_name + "_Workbench", folder, cls, factory)
    option = data("IO", unreal.AtlasInteractionOption)
    option.set_editor_property("default_display_text", label)
    execution = option.get_editor_property("execution")
    if not execution.import_text('/Script/AtlasInteraction.AtlasInteractionAbilityExecution(Ability="' + ability.generated_class().get_path_name() + '",CompletionPolicy=ExplicitOutcome)'):
        raise RuntimeError("Could not configure the workbench ability on its interaction.")
    option.set_editor_property("execution", execution)
    profile = data("IP", unreal.AtlasInteractionProfile)
    profile.set_editor_property("options", [option])
    sub = unreal.get_engine_subsystem(unreal.SubobjectDataSubsystem)
    lib = unreal.SubobjectDataBlueprintFunctionLibrary
    handles = sub.k2_gather_subobject_data_for_blueprint(station)
    def add(cls, name):
        params = unreal.AddNewSubobjectParams(parent_handle=handles[0], new_class=cls, blueprint_context=station)
        handle, error = sub.add_new_subobject(params)
        if str(error):
            raise RuntimeError(str(error))
        sub.rename_subobject(handle, name)
        return lib.get_object_for_blueprint(lib.get_data(handle), station)
    mesh = add(unreal.StaticMeshComponent, "WorkbenchMesh")
    mesh.set_editor_property("static_mesh", unreal.load_asset("/Engine/BasicShapes/Cube"))
    mesh.set_editor_property("relative_scale3d", unreal.Vector(1.2, 0.8, 0.7))
    add(unreal.AtlasInteractionTargetComponent, "InteractionTarget").set_editor_property("interaction_profile", profile)
    templates = [lib.get_object_for_blueprint(lib.get_data(h), station) for h in handles]
    station_template = next(c for c in templates if isinstance(c, unreal.AtlasCraftingStationComponent))
    if not unreal.AtlasInventoryModAuthoringLibrary.set_station_policy_template(station_template, policy.generated_class()):
        raise RuntimeError("Could not assign the workbench request policy to its component template.")
    if not unreal.BlueprintEditorLibrary.compile_blueprint(station):
        raise RuntimeError("Could not compile the configured workbench Blueprint.")
    unreal.get_default_object(station.generated_class()).set_editor_property("replicates", True)
    return [policy, ability, option, profile]


def create_ingredient_glow(folder, ingredient):
    """The Blueprint owns the reveal timing. Each definition can override the light radius."""
    factory = unreal.BlueprintFactory()
    factory.set_editor_property("parent_class", unreal.PointLightComponent)
    glow = unreal.AssetToolsHelpers.get_asset_tools().create_asset(
        "BPC_IngredientGlow", folder, unreal.Blueprint, factory)
    if not glow:
        raise RuntimeError("Could not create the ingredient light component.")
    graph = unreal.BlueprintGraphEditor.get_graph_editor_by_name(glow, "EventGraph")
    graph.remove_nodes(list(graph.list_all_nodes()))
    flow = CraftGraph(glow, event="ReceiveBeginPlay")
    delay = flow.call("Engine.KismetSystemLibrary:Delay")
    hide = flow.call("Engine.SceneComponent:SetVisibility")
    flow.value(delay, "Duration", "1.5")
    flow.value(hide, "bNewVisibility", "false")
    flow.link(flow.entry, "then", delay, "execute")
    flow.link(delay, "then", hide, "execute")
    flow.editor.set_node_pos(delay, unreal.IntPoint(320, 0))
    flow.editor.set_node_pos(hide, unreal.IntPoint(660, 0))
    if not flow.editor.compile_blueprint(glow):
        raise RuntimeError("Could not compile BPC_IngredientGlow.")

    cls = glow.generated_class()
    defaults = unreal.get_default_object(cls)
    defaults.set_editor_property("cast_shadows", False)
    defaults.set_editor_property("use_inverse_squared_falloff", False)
    defaults.set_editor_property("intensity", 3.0)
    defaults.set_editor_property("attenuation_radius", 80.0)
    defaults.set_editor_property("light_color", unreal.Color(100, 220, 255, 255))
    fragments = list(ingredient.get_editor_property("fragments"))
    presentation = next((f for f in fragments if isinstance(f, unreal.InventoryFragment_WorldActor)), None)
    if presentation is None:
        presentation = unreal.new_object(unreal.InventoryFragment_WorldActor, outer=ingredient)
        presentation.set_editor_property("static_mesh", unreal.load_asset("/Engine/BasicShapes/Cube"))
        ingredient.set_editor_property("fragments", [*fragments, presentation])
    template = unreal.AtlasInventoryModAuthoringLibrary.edit_world_behavior(presentation, cls, True)
    if not template:
        raise RuntimeError("Could not configure BPC_IngredientGlow on DA_Ingredient.")
    template.set_editor_property("attenuation_radius", 140.0)
    return glow


def configure_pickup(pickup, plugin_name, folder, ingredient, *, label="Pick up ingredient"):
    tools = unreal.AssetToolsHelpers.get_asset_tools()
    assets = []
    def data_asset(name, cls):
        factory = unreal.DataAssetFactory()
        factory.set_editor_property("data_asset_class", cls)
        asset = tools.create_asset(name, folder, cls, factory)
        assets.append(asset)
        return asset
    unreal.BlueprintEditorLibrary.reparent_blueprint(pickup, unreal.AtlasInteractiveWorldCollectable)
    subs = unreal.get_engine_subsystem(unreal.SubobjectDataSubsystem)
    parent = subs.k2_gather_subobject_data_for_blueprint(pickup)[0]
    handle, error = subs.add_new_subobject(unreal.AddNewSubobjectParams(parent_handle=parent, new_class=unreal.StaticMeshComponent, blueprint_context=pickup))
    if str(error):
        raise RuntimeError(str(error))
    subs.rename_subobject(handle, "PickupMesh")
    lib = unreal.SubobjectDataBlueprintFunctionLibrary
    mesh = lib.get_object_for_blueprint(lib.get_data(handle), pickup)
    mesh.set_static_mesh(unreal.load_asset("/Engine/BasicShapes/Cube"))
    mesh.set_editor_property("relative_scale3d", unreal.Vector(0.18, 0.1, 0.1))
    mesh.set_collision_profile_name("BlockAllDynamic")
    if not unreal.BlueprintEditorLibrary.compile_blueprint(pickup):
        raise RuntimeError("Could not compile the pickup.")
    defaults = unreal.get_default_object(pickup.generated_class())
    ref = unreal.ComponentReference()
    ref.set_editor_property("component_property", "PickupMesh")
    defaults.set_editor_property("item_presentation_mesh", ref)
    seed = unreal.AtlasContainerInitialItem()
    seed.set_editor_property("item_definition", ingredient)
    seed.set_editor_property("stack_count", 1)
    container = defaults.get_component_by_class(unreal.AtlasInventorySingleItemContainerComponent)
    container.set_editor_property("initial_contents_mode", unreal.AtlasContainerInitialContentsMode.AUTHORED_ITEMS)
    container.set_editor_property("initial_item", seed)
    option = data_asset("IO_" + plugin_name + "_PickupItem", unreal.AtlasInteractionOption)
    option.set_editor_property("default_display_text", label)
    execution = option.get_editor_property("execution")
    if not execution.import_text('/Script/AtlasInteraction.AtlasInteractionActionExecution(Endpoint=Target,Action=(TagName="Interaction.Operation.Inventory.Pickup"))'):
        raise RuntimeError("The public pickup action is unavailable.")
    option.set_editor_property("execution", execution)
    profile = data_asset("IP_" + plugin_name + "_ItemPickup", unreal.AtlasInteractionProfile)
    profile.set_editor_property("options", [option])
    defaults.get_component_by_class(unreal.AtlasInteractionTargetComponent).set_editor_property("interaction_profile", profile)
    return assets


def starter_plan(plugin_name, name, options, *, local_ingredient):
    """Keep the plan, inventory registration index and primary asset identical across both entry points."""
    root = "Inventory/Items/" + (name or "ExampleItem")
    key = f"{plugin_name}_{name}" if name else plugin_name
    names = ["DA_ExampleItem", "DA_InventoryContent"]
    if local_ingredient:
        names.append("Crafting/DA_Ingredient")
    if local_ingredient or "Crafting" in options or "Workbench" in options:
        names.append("Crafting/DA_ExampleRecipe")
    if "Workbench" in options:
        names.extend("Workbench/" + value for value in (
            "B_ExampleStation", "BP_WorkbenchPolicy", "GA_WorkbenchCraft", f"IO_{key}_Workbench", f"IP_{key}_Workbench"))
    if "Pickup" in options:
        names.extend("Pickup/" + value for value in (
            "B_IngredientPickup" if local_ingredient else "B_ItemPickup", f"IO_{key}_PickupItem", f"IP_{key}_ItemPickup"))
    if "IngredientGlow" in options:
        names.append("Pickup/BPC_IngredientGlow")
    primary = "Crafting/DA_ExampleRecipe.DA_ExampleRecipe" if local_ingredient else "DA_ExampleItem.DA_ExampleItem"
    return dict(assets=[root + "/" + value for value in names], inventory=[1],
                conflicts=["Inventory/Crafting/" + (name or "ExampleItem") + "/DA_InventoryContent"],
                primary_asset=f"/{plugin_name}/{root}/{primary}")


def starter_recipe(recipe, content_id, product, ingredient, catalog_ingredient):
    stations = unreal.GameplayTagContainer()
    if not stations.import_text('(GameplayTags=((TagName="Inventory.Crafting.Station.Workbench")))'):
        raise RuntimeError("Inventory's Workbench station tag is unavailable.")
    recipe.set_editor_property("recipe_id", content_id + ".Recipe")
    recipe.set_editor_property("requires_active_content", True)
    recipe.set_editor_property("required_station_tags", stations)
    input_spec = unreal.AtlasCraftingIngredientSpec()
    # These struct members are EditDefaultsOnly. Import a complete value, then
    # assign it to the recipe asset instead of editing a temporary instance.
    selector = (f'AcceptedDefinitions=("{ingredient.get_path_name()}")' if ingredient
                else f'AcceptedItemIds=({catalog_ingredient.export_text()})')
    if not input_spec.import_text(f"({selector},Quantity=1)"):
        raise RuntimeError("Could not configure the crafting ingredient.")
    recipe.set_editor_property("ingredients", [input_spec])
    effect = unreal.new_object(unreal.AtlasCraftingProduceItemsEffect, outer=recipe)
    output = unreal.AtlasCraftingProductSpec()
    output.set_editor_property("item_definition", product)
    effect.set_editor_property("product_specs", [output])
    recipe.set_editor_property("effects", [effect])
    return stations


def draft_starter(plugin_name, name, content_id, plan, *, catalog_ingredient=None):
    """Generate only the planned packages. Callers may extend the plan with additional owned assets."""
    root = "/" + plugin_name + "/"
    folder = root + plan["assets"][0].rsplit("/", 1)[0]
    legacy = root + "Inventory/Crafting/" + (name or "ExampleItem") + "/DA_InventoryContent"
    packages = [root + value for value in plan["assets"]]
    for package in [legacy, *packages]:
        if (unreal.EditorAssetLibrary.does_asset_exist(package) or
                unreal.find_object(None, package + "." + package.rsplit("/", 1)[1])):
            raise RuntimeError("Choose a new item name. An asset already exists at " + package)
    tools = unreal.AssetToolsHelpers.get_asset_tools()
    assets = []

    def create(path, cls, *, actor=False):
        destination, leaf = (folder + "/" + path).rsplit("/", 1)
        factory = unreal.BlueprintFactory() if actor else unreal.DataAssetFactory()
        factory.set_editor_property("parent_class" if actor else "data_asset_class", cls)
        asset = tools.create_asset(leaf, destination, unreal.Blueprint if actor else cls, factory)
        if not asset:
            raise RuntimeError("Could not create " + path)
        assets.append(asset)
        return asset

    def planned(path):
        return folder + "/" + path in packages

    def definition(path, label):
        item = create(path, unreal.AtlasInventoryItemDefinition)
        item.set_editor_property("display_name", label)
        item.set_editor_property("max_stack_count", 20)
        world = unreal.new_object(unreal.InventoryFragment_WorldActor, outer=item)
        world.set_editor_property("static_mesh", unreal.load_asset("/Engine/BasicShapes/Cube"))
        item.set_editor_property("fragments", [world])
        return item

    key = f"{plugin_name}_{name}" if name else plugin_name
    product = definition("DA_ExampleItem", name or plugin_name)
    content = create("DA_InventoryContent", unreal.AtlasInventoryContentSet)
    content.set_editor_property("content_id", content_id + ".item")
    ingredient = definition("Crafting/DA_Ingredient", "Example ingredient") if planned("Crafting/DA_Ingredient") else None
    content.set_editor_property("items", [product, ingredient] if ingredient else [product])
    if planned("Crafting/DA_ExampleRecipe"):
        recipe = create("Crafting/DA_ExampleRecipe", unreal.AtlasCraftingRecipeDefinition)
        stations = starter_recipe(recipe, content_id, product, ingredient, catalog_ingredient)
        content.set_editor_property("recipes", [recipe])
        if planned("Workbench/B_ExampleStation"):
            station = create("Workbench/B_ExampleStation", unreal.Actor, actor=True)
            sub = unreal.get_engine_subsystem(unreal.SubobjectDataSubsystem)
            root_handle = sub.k2_gather_subobject_data_for_blueprint(station)[0]
            handle, error = sub.add_new_subobject(unreal.AddNewSubobjectParams(
                parent_handle=root_handle, new_class=unreal.AtlasCraftingStationComponent, blueprint_context=station))
            if str(error):
                raise RuntimeError(str(error))
            lib = unreal.SubobjectDataBlueprintFunctionLibrary
            lib.get_object_for_blueprint(lib.get_data(handle), station).set_editor_property("station_tags", stations)
            assets.extend(create_workbench(folder + "/Workbench", key, station, recipe, label="Craft " + (name or plugin_name)))
    pickup_path = "Pickup/B_IngredientPickup" if ingredient else "Pickup/B_ItemPickup"
    if planned(pickup_path):
        pickup = create(pickup_path, unreal.AtlasInventoryWorldCollectable, actor=True)
        assets.extend(configure_pickup(pickup, key, folder + "/Pickup", ingredient or product,
                                       label="Pick up ingredient" if ingredient else "Pick up item"))
    if planned("Pickup/BPC_IngredientGlow"):
        assets.append(create_ingredient_glow(folder + "/Pickup", ingredient))
    errors = list(content.validate_content())
    if errors:
        raise RuntimeError("; ".join(str(error) for error in errors))
    return assets


def populate_starter(plugin_name, content_id, plan, draft, extra_actions=None):
    feature = unreal.load_asset(f"/{plugin_name}/{plugin_name}")
    if not feature or list(feature.get_editor_property("actions")):
        raise RuntimeError("Inventory starter requires a new empty Game Feature Data.")
    assets = draft()
    if [asset.get_path_name().split(".")[0] for asset in assets] != [f"/{plugin_name}/{p}" for p in plan["assets"]]:
        raise RuntimeError("The item packages did not match the preview. No feature changes were made.")
    action = unreal.new_object(unreal.AtlasGameFeatureAction_AddInventoryContent, outer=feature)
    action.set_editor_property("content", assets[plan["inventory"][0]])
    additional = extra_actions(feature, assets, content_id) if extra_actions else []
    feature.set_editor_property("actions", [action, *additional])
    for asset in [*assets, feature]:
        if not unreal.EditorAssetLibrary.save_loaded_asset(asset, only_if_is_dirty=False):
            raise RuntimeError("Could not save " + asset.get_path_name())
    result = dict(plugin=plugin_name, id=content_id, primary_asset=plan["primary_asset"],
                  assets=[asset.get_path_name() for asset in [*assets, feature]])
    recipes = assets[plan["inventory"][0]].get_editor_property("recipes")
    if recipes:
        result["recipeId"] = str(recipes[0].get_editor_property("recipe_id"))
    return result


def plan_addition(plugin_name, name, *, options=None):
    if options is not None:
        unknown = set(options) - {"Workbench", "Pickup", "IngredientGlow"}
        if unknown:
            raise ValueError("Unsupported inventory options: " + ", ".join(sorted(unknown)))
        return starter_plan(plugin_name, name, options, local_ingredient=True)
    # Keep the original sample layout for scripts that omit the new options argument.
    folder = "Inventory/Crafting/" + (name or "ExampleItem") + "/"
    key = f"{plugin_name}_{name}" if name else plugin_name
    names = ("DA_Ingredient", "DA_ExampleItem", "DA_ExampleRecipe", "DA_InventoryContent",
             "BP_WorkbenchPolicy", "GA_WorkbenchCraft", f"IO_{key}_Workbench", f"IP_{key}_Workbench",
             f"IO_{key}_PickupItem", f"IP_{key}_ItemPickup", "B_ExampleStation", "B_IngredientPickup",
             "BPC_IngredientGlow")
    return dict(assets=[folder + value for value in names], inventory=[3],
                conflicts=["Inventory/Items/" + (name or "ExampleItem") + "/DA_InventoryContent"])


def draft_addition(plugin_name, name, content_id, *, options=None):
    if options is not None:
        return draft_starter(plugin_name, name, content_id, plan_addition(plugin_name, name, options=options))
    folder = "/" + plugin_name + "/Inventory/Crafting/" + (name or "ExampleItem")
    names = [path.rsplit("/", 1)[1] for path in plan_addition(plugin_name, name)["assets"]]
    if any(unreal.EditorAssetLibrary.does_asset_exist(folder + "/" + name) or
           unreal.find_object(None, folder + "/" + name + "." + name) for name in names):
        raise RuntimeError("Inventory starter destination already contains assets.")
    factory = unreal.DataAssetFactory()
    factory.set_editor_property("data_asset_class", unreal.AtlasInventoryItemDefinition)
    ingredient = unreal.AssetToolsHelpers.get_asset_tools().create_asset(
        "DA_Ingredient", folder, unreal.AtlasInventoryItemDefinition, factory)
    if ingredient is None:
        raise RuntimeError("Could not create the ingredient definition.")
    # The definition generates its own stable ID; identity is deliberately hidden from Python editing.
    ingredient.set_editor_property("display_name", "Example ingredient")
    glow = create_ingredient_glow(folder, ingredient)
    tag = unreal.GameplayTag()
    if not tag.import_text('(TagName="Inventory.Crafting.Station.Workbench")'):
        raise RuntimeError("Inventory's Workbench station tag is unavailable.")
    library = unreal.AtlasInventoryModAuthoringLibrary
    created = library.create_inventory_mod_example(folder, unreal.Name(content_id + ".workbench"), ingredient, tag)
    if created is None:
        raise RuntimeError("Inventory helper rejected the example; inspect its failure text.")
    content, failure = created
    if content is None or str(failure):
        raise RuntimeError(str(failure))
    # Both definitions belong to this mod; register the ingredient as well as its output.
    content.set_editor_property("items", [*content.get_editor_property("items"), ingredient])
    errors = list(content.validate_content())
    if errors:
        raise RuntimeError("; ".join(str(error) for error in errors))
    item = content.get_editor_property("items")[0]
    recipe = content.get_editor_property("recipes")[0]
    actor_result = library.create_inventory_example_actors(folder, ingredient, tag)
    if actor_result is None:
        raise RuntimeError("Could not create the station and pickup example.")
    station, pickup, failure = actor_result
    if station is None or pickup is None or str(failure):
        raise RuntimeError(str(failure))
    key = f"{plugin_name}_{name}" if name else plugin_name
    workbench = create_workbench(folder, key, station, recipe)
    pickup_assets = configure_pickup(pickup, key, folder, ingredient)
    return [ingredient, item, recipe, content, *workbench, *pickup_assets, station, pickup, glow]


def populate_template(plugin_name, content_id, *, options=None):
    """Populate a new mounted Game Feature; never overwrite an asset or alter a map."""
    if options is not None:
        plan = plan_addition(plugin_name, "", options=options)
        return populate_starter(plugin_name, content_id, plan, lambda: draft_starter(plugin_name, "", content_id, plan))
    data = unreal.load_asset("/" + plugin_name + "/" + plugin_name)
    if data is None or list(data.get_editor_property("actions")):
        raise RuntimeError("Inventory starter requires a new empty Game Feature Data.")
    assets = draft_addition(plugin_name, "", content_id)
    recipe, content = assets[2:4]
    action = unreal.new_object(unreal.AtlasGameFeatureAction_AddInventoryContent, outer=data)
    action.set_editor_property("content", content)
    data.set_editor_property("actions", [action])
    assets.insert(4, data)
    for asset in assets:
        if not unreal.EditorAssetLibrary.save_loaded_asset(asset, only_if_is_dirty=False):
            raise RuntimeError("Could not save " + asset.get_path_name())
    return {
        "plugin": plugin_name, "id": content_id,
        "assets": [asset.get_path_name() for asset in assets],
        "recipeId": str(recipe.get_editor_property("recipe_id")),
    }


if __name__ == "__main__":
    example = create_example()
    project = Path(unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir()))
    output = project / "Saved/InventoryModExample"
    output.mkdir(parents=True, exist_ok=True)
    (output / "authoring.json").write_text(json.dumps(example, indent=2), encoding="utf-8")
    unreal.log("Inventory example saved. Inspect it before packaging with the Mod Wizard.")
