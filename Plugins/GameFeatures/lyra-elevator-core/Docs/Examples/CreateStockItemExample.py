# Copyright Callback LLP. All Rights Reserved.
"""Build independent item examples from public visuals and selected ElevatorCore defaults."""
import json
from pathlib import Path
import runpy

import unreal


def example(preset):
    rows = json.loads(Path(__file__).with_name("StockItems.json").read_text(encoding="utf-8"))
    if preset not in rows:
        raise ValueError(f"Unknown item example {preset}. Choose a listed ElevatorCore item.")
    return rows[preset]


def recipe():
    return runpy.run_path(str(Path(__file__).with_name("CreateItemSurfaceModExample.py")))


def options(row):
    parts = ["Pickup"]
    if "grip" in row:
        parts.append("Equippable")
    if row["kind"] == "throw":
        parts.append("Throwable")
    if row["kind"] == "ingredient":
        parts.append("Crafting")
    return parts


def plan_addition(plugin_name, name, preset="ID_Coggy"):
    return recipe()["plan_addition"](plugin_name, name, options=options(example(preset)))


def parsed(value, text):
    if not value.import_text(text):
        raise RuntimeError(f"Cannot read {type(value).__name__} in the item example.")
    return value


def tag(name):
    value = parsed(unreal.GameplayTag(), f'(TagName="{name}")')
    if name not in value.export_text():
        raise ValueError(f"The ModKit does not define {name}.")
    return value


def tags(names):
    entries = ",".join(tag(name).export_text() for name in names)
    return parsed(unreal.GameplayTagContainer(), f"(GameplayTags=({entries}))")


def set_item(item, row, icon):
    item.set_editor_property("display_name", row["name"])
    item.set_editor_property("max_stack_count", row["stack"])
    item.set_editor_property("category_tags", tags(row["categories"]))
    if row["tags"]:
        item.set_editor_property("gameplay_tags", tags(row["tags"]))
    if row["stats"]:
        item.set_editor_property("stat_tags", {tag(k): v for k, v in row["stats"].items()})
    icons = unreal.new_object(unreal.InventoryFragment_InventoryIcons, outer=item)
    icons.set_editor_property("icon", icon)
    icons.set_editor_property("large_icon", icon)
    fragments = list(item.get_editor_property("fragments"))
    item.set_editor_property("fragments", [*fragments, icons])


def set_melee(equipment, attack):
    equipment.set_editor_property("instance_class", unreal.AtlasCombatEquipmentInstance)
    equipment.set_editor_property("presentation_style", "Melee")
    policy_class = unreal.load_class(None, "/Script/AtlasCombat.AtlasNoResourceCostPolicy")
    cost = unreal.new_object(policy_class, outer=equipment)
    # Build EditDefaultsOnly structs in one pass. Only the new equipment owns the resource policy.
    delivery = (f"MaxRange={attack['MaxRange']},SweepRadius={attack['SweepRadius']},"
                f"SweepHalfHeight={attack['SweepHalfHeight']},bRequireLineOfSight=True,"
                "TargetObjectTypes=(ObjectTypeQuery3,ObjectTypeQuery8,ObjectTypeQuery6,"
                "ObjectTypeQuery2,ObjectTypeQuery4,ObjectTypeQuery11)")
    wear = (f"bUseImpactSurfaceCosts=True,MinimumBaseWear={attack['MinimumBaseWear']},"
            f"MaximumBaseWear={attack['MaximumBaseWear']}")
    spec = parsed(unreal.AtlasEquipmentActionSpec(), (
        '(ActionId=(ActionTag=(TagName="Equipment.Action.Attack.Melee")),DisplayName=INVTEXT("Attack"),'
        'Activation=/Script/AtlasEquipment.AtlasEquipmentRoutedInputActivation('
        'Route=(TagName="Input.Equipment.Primary"),Trigger=WhileHeld),'
        'Behavior=/Script/AtlasCombat.AtlasMeleeActionBehavior(Melee=('
        f'Delivery=({delivery}),Timing=(RecoveryDurationSeconds={attack["RecoveryDurationSeconds"]}),'
        f'ImpactDurability=({wear}),Cadence=(RoundsPerMinute={attack["RoundsPerMinute"]},bAutomatic=True),'
        f'ResourcePolicy="{cost.get_path_name()}",Damage=(bDealsDamage=True,BaseDamage=(Value={attack["damage"]})),'
        'Presentation=(bAnimateCharacter=True,bAnimateEquipment=False))))'))
    equipment.set_editor_property("action_specs", [spec])


def tune_weapon(item, equipment, row):
    attack = row["attack"]
    if row["kind"] == "melee":
        set_melee(equipment, attack)
        return
    actions = list(equipment.get_editor_property("action_specs"))
    # Read the public factory's resource policy and projectile class from its typed payload.
    source = actions[0].get_editor_property("behavior").export_text()
    payload = parsed(unreal.AtlasRangedActionBehavior(), source[source.index("("):])
    data = payload.get_editor_property("ranged")
    policy = data.get_editor_property("resource_policy")
    delivery = f'MaxRange={attack["MaxRange"]},SweepRadius={attack["SweepRadius"]}'
    if "magazine" in row:
        store = next(f for f in item.get_editor_property("fragments") if isinstance(f, unreal.InventoryFragment_Magazine))
        magazine, = store.get_editor_property("magazines")
        size = row["magazine"]
        parsed(magazine, (f'(MagazineId="Primary",Capacity={size["Capacity"]},InitialRounds={size["InitialRounds"]},'
                          f'CompatibleAmmo=((AmmoDefinitionId={size["ammo"]})))'))
        store.set_editor_property("magazines", [magazine])
        delivery += ",Mode=Hitscan"
    else:
        projectile = data.get_editor_property("delivery").get_editor_property("projectile_class")
        ballistics = ",".join(f"{key}={value}" for key, value in row["ballistics"].items())
        delivery += (f',Mode=ThrownActor,ProjectileClass="{projectile.get_path_name()}",'
                     f'ProjectileBallistics=({ballistics})')
    behavior = (
        f'/Script/AtlasCombat.AtlasRangedActionBehavior(Ranged=(Delivery=({delivery}),'
        f'ResourcePolicy="{policy.get_path_name()}",Damage=(bDealsDamage=True,BaseDamage=(Value={attack["damage"]})),'
        f'Cadence=(RoundsPerMinute={attack["RoundsPerMinute"]},bAutomatic=True),'
        'Presentation=(bAnimateCharacter=True,bAnimateEquipment=False)))')
    spec = actions[0].export_text()
    if spec.count(source) != 1:
        raise RuntimeError("The ranged equipment template has an unexpected action spec.")
    actions[0] = parsed(unreal.AtlasEquipmentActionSpec(), spec.replace(source, behavior))
    equipment.set_editor_property("action_specs", actions)


def set_ingredient(assets, item, row):
    # Demonstrate the direction of a catalog reference: this mod supplies scrap, the game supplies nails.
    recipe_asset = next(a for a in assets if isinstance(a, unreal.AtlasCraftingRecipeDefinition))
    ingredient = parsed(unreal.AtlasCraftingIngredientSpec(),
                        f'(AcceptedDefinitions=("{item.get_path_name()}"),Quantity=1)')
    product = unreal.AtlasCraftingProductSpec()
    product.set_editor_property("item_definition_id", parsed(unreal.PrimaryAssetId(), row["product"]))
    effect, = recipe_asset.get_editor_property("effects")
    effect.set_editor_property("product_specs", [product])
    recipe_asset.set_editor_property("ingredients", [ingredient])


def draft_addition(plugin_name, name, content_id, preset="ID_Coggy"):
    row = example(preset)
    mesh = unreal.load_asset(row["mesh"])
    icon = unreal.load_asset(row["icon"])
    if not isinstance(mesh, unreal.StaticMesh) or not isinstance(icon, unreal.Texture2D):
        raise RuntimeError(f"Missing stock model or icon for {preset}. Check the ModKit installation.")
    plan = plan_addition(plugin_name, name, preset)
    assets = recipe()["draft_item"](plugin_name, name, content_id, plan, options(row), row["kind"] == "firearm",
                                    model=mesh, ammo_id=row.get("magazine", {}).get("ammo"))
    item = assets[0]
    set_item(item, row, icon)
    if "grip" in row:
        visual = next(f for f in item.get_editor_property("fragments") if isinstance(f, unreal.InventoryFragment_WorldActor))
        settings = visual.get_editor_property("visual_settings")
        settings.set_editor_property("grip", row["grip"])
        visual.set_editor_property("visual_settings", settings)
        equipment = next(a for a in assets if isinstance(a, unreal.AtlasEquipmentDefinition))
        if "attack" in row:
            tune_weapon(item, equipment, row)
    if row["kind"] == "ingredient":
        set_ingredient(assets, item, row)
    errors = assets[1].validate_content()
    if errors:
        raise RuntimeError("; ".join(str(error) for error in errors))
    return assets


def populate_template(plugin_name, content_id, preset="ID_Coggy"):
    plan = plan_addition(plugin_name, "", preset)
    return recipe()["inventory_owner"]()["populate_starter"](
        plugin_name, content_id, plan, lambda: draft_addition(plugin_name, "", content_id, preset))
