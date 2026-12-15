# Copyright Callback LLP. All Rights Reserved.
"""Sentence perk granting a reversible maximum-health bonus through GAS."""
from pathlib import Path
import runpy
import unreal


def plan_addition(plugin_name, name):
    folder = "Progression/Perks/Sentence/" + name + "/"
    return dict(assets=[folder + prefix + name for prefix in ("GE_", "GA_", "DA_")])


def draft_addition(plugin_name, name, content_id):
    folder = "/" + plugin_name + "/Progression/Perks/Sentence/" + name
    names = ("GA_" + name, "DA_" + name, "GE_" + name)
    if any(unreal.EditorAssetLibrary.does_asset_exist(folder + "/" + name) or
           unreal.find_object(None, folder + "/" + name + "." + name) for name in names):
        raise RuntimeError("Perk starter destination already contains assets.")
    tools = unreal.AssetToolsHelpers.get_asset_tools()
    factory = unreal.BlueprintFactory()
    factory.set_editor_property("parent_class", unreal.AtlasGameplayAbility)
    ability = tools.create_asset(names[0], folder, unreal.Blueprint, factory)
    if ability is None:
        raise RuntimeError("Could not create the public ability Blueprint.")
    editor = unreal.BlueprintEditorLibrary
    factory.set_editor_property("parent_class", unreal.GameplayEffect)
    effect = tools.create_asset(names[2], folder, unreal.Blueprint, factory)
    if not effect or not editor.compile_blueprint(effect):
        raise RuntimeError("Could not create the passive Gameplay Effect.")
    modifiers = []
    for field in ("MaxHealthCap", "MaxHealth"):
        modifier = unreal.GameplayModifierInfo()
        owner = "/Script/AtlasAbilitiesSystemRuntime.AtlasHealthSet"
        if not modifier.import_text(f'(Attribute=(AttributeName="{field}",Attribute={owner}:{field},AttributeOwner="{owner}"),'
                                    'ModifierOp=AddBase,ModifierMagnitude=(MagnitudeCalculationType=ScalableFloat,ScalableFloatMagnitude=(Value=15)))'):
            raise RuntimeError("Cannot set the public health attribute " + field)
        modifiers.append(modifier)
    effect_defaults = unreal.get_default_object(effect.generated_class())
    effect_defaults.set_editor_property("duration_policy", unreal.GameplayEffectDurationType.INFINITE)
    effect_defaults.set_editor_property("modifiers", modifiers)
    handle_type = editor.get_struct_type(unreal.load_object(None, "/Script/GameplayAbilities.ActiveGameplayEffectHandle"))
    if not editor.add_member_variable(ability, "AppliedBonus", handle_type) or not editor.compile_blueprint(ability):
        raise RuntimeError("Could not create the passive effect handle.")
    graph = runpy.run_path(str(Path(__file__).with_name("EntityModStarter.py")))["ExampleGraph"](ability)
    activate = graph.event("K2_ActivateAbility")
    apply = graph.call("/Script/GameplayAbilities.GameplayAbility:BP_ApplyGameplayEffectToOwner")
    remember = graph.graph.add_set_member_variable_node("AppliedBonus")
    graph.link(activate, "then", apply, "execute")
    graph.value(apply, "GameplayEffectClass", effect.generated_class().get_path_name())
    graph.link(apply, "then", remember, "execute")
    graph.link(apply, "ReturnValue", remember, "AppliedBonus")
    stop = graph.event("K2_OnEndAbility")
    remove = graph.call("/Script/GameplayAbilities.GameplayAbility:BP_RemoveGameplayEffectFromOwnerWithHandle")
    handle = graph.member("AppliedBonus")
    graph.link(stop, "then", remove, "execute")
    graph.link(handle, "AppliedBonus", remove, "Handle")
    for node, x, y in ((activate, 0, 0), (apply, 300, 0), (remember, 690, 0),
                       (stop, 0, 430), (handle, 40, 590), (remove, 380, 430)):
        editor.set_node_pos(node, unreal.IntPoint(x, y))
    graph.graph.add_comment_node("Grant the health bonus and retain its effect handle", unreal.Vector2D(-25, -100), unreal.Vector2D(995, 75))
    graph.graph.add_comment_node("Remove this perk's bonus when the ability ends", unreal.Vector2D(-25, 315), unreal.Vector2D(830, 75))
    fixed = unreal.get_default_object(unreal.load_class(None, '/Script/AtlasContentEditor.AtlasPlaygroundAuthoringLibrary')).call_method('EnsureExampleNodeIds', (ability,))
    if fixed is None or fixed[-1]:
        raise RuntimeError("Invalid perk graph identities: " + str(fixed))
    if not editor.compile_blueprint(ability):
        raise RuntimeError("Perk ability Blueprint does not compile.")
    defaults = unreal.get_default_object(ability.generated_class())
    defaults.set_editor_property("instancing_policy", unreal.GameplayAbilityInstancingPolicy.INSTANCED_PER_ACTOR)
    defaults.set_editor_property("activation_policy", unreal.AtlasAbilityActivationPolicy.ON_SPAWN)
    defaults.set_editor_property("net_execution_policy", unreal.GameplayAbilityNetExecutionPolicy.SERVER_ONLY)
    # Refresh the Blueprint's post-construction defaults for instances spawned in this editor session.
    if not editor.compile_blueprint(ability):
        raise RuntimeError("Could not compile the passive perk with its activation settings.")

    factory = unreal.DataAssetFactory()
    factory.set_editor_property("data_asset_class", unreal.RoguelikePerkDefinition)
    perk = tools.create_asset(names[1], folder, unreal.RoguelikePerkDefinition, factory)
    if perk is None:
        raise RuntimeError("Could not create the perk definition.")
    presentation = unreal.new_object(unreal.RoguelikePerkPresentationFragment, outer=perk)
    presentation.set_editor_property("display_name", "Extra vitality")
    presentation.set_editor_property("description", "Increases maximum health by 15 while active.")
    grant = unreal.new_object(unreal.RoguelikePerkAbilityFragment, outer=perk)
    grant.set_editor_property("gameplay_ability", ability.generated_class())
    perk.set_editor_property("fragments", [presentation, grant])
    return [effect, ability, perk]


def addition_actions(feature, assets, content_id):
    pool = unreal.GameplayTag()
    if not pool.import_text('(TagName="Perk.Pool.Sentence")'):
        raise RuntimeError("The published KLETKA sentence-perk pool is unavailable.")
    contribution = unreal.RoguelikePerkContribution()
    contribution.set_editor_property("pool", pool)
    contribution.set_editor_property("definition", assets[-1])
    # The owner generates the rule ID and perk ID. Do not copy IDs from another mod.
    action = unreal.new_object(unreal.RoguelikeGameFeatureAction_AddPerkContent, outer=feature)
    action.set_editor_property("entries", [contribution])
    return [action]


def populate_template(plugin_name, content_id):
    feature = unreal.load_asset("/" + plugin_name + "/" + plugin_name)
    if feature is None or list(feature.get_editor_property("actions")):
        raise RuntimeError("Perk starter requires a new empty Game Feature Data.")
    assets = draft_addition(plugin_name, "ExamplePerk", content_id)
    feature.set_editor_property("actions", addition_actions(feature, assets, content_id))
    for asset in [*assets, feature]:
        if not unreal.EditorAssetLibrary.save_loaded_asset(asset, only_if_is_dirty=False):
            raise RuntimeError("Could not save " + asset.get_path_name())
    return {"plugin": plugin_name, "id": content_id,
            "assets": [asset.get_path_name() for asset in [*assets, feature]],
            "pool": "Perk.Pool.Sentence"}
