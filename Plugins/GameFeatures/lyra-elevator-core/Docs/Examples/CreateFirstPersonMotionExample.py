# Copyright Callback LLP. All Rights Reserved.
"""Add a reusable first-person walk cycle for one equipment style.

Run inside the ModKit editor. Use the same public Rig Id, animation setting and
supported skeletons as the receiving character. For an animation-free example
use create_motion(feature, "Example.Robot", "Tool", animation_free=True,
                  slot="Inventory.Equipment.Slot.Fallback.Hands").
Choose a style used by your equipment definition and a Camera Relative rig.
Save the returned profile and GameFeatureData after reviewing their fields.
Deactivate the Game Feature to restore the previous motion. If two contributions
use the same highest priority the equipment manager reports a conflict.
"""
import unreal


def create_motion(feature, rig_id, style, *, slot=None, skeletons=(), animation_free=False,
                  view_tuning=False,
                  priority=10, target=unreal.Character, name="DA_HandMotion"):
    """Create one draft in the same mod. Never write into a base-game asset."""
    if not isinstance(feature, unreal.GameFeatureData):
        raise TypeError("Select the mod's GameFeatureData.")
    if not rig_id or not style or not name.isidentifier():
        raise ValueError("Provide a Rig Id, equipment style and unique asset name.")
    if not animation_free and not skeletons:
        raise ValueError("Animated rigs require the supported skeletons.")
    if any(not isinstance(item, unreal.Skeleton) for item in skeletons):
        raise TypeError("Expected Skeleton assets.")
    mount = feature.get_path_name().split("/", 2)[1]
    if not mount or mount in ("Game", "Engine"):
        raise ValueError("Use a Game Feature plugin mount.")
    folder = "/" + mount + "/Equipment/Presentation"
    if unreal.EditorAssetLibrary.does_asset_exist(folder + "/" + name):
        raise FileExistsError(name)

    keys = []
    for time, lateral in ((0.0, 0.0), (0.25, 0.8), (0.5, 0.0), (0.75, -0.8), (1.0, 0.0)):
        key = unreal.AtlasFirstPersonMotionKey()
        key.set_editor_property("time", time)
        key.set_editor_property("location", unreal.Vector(0.0, lateral, 0.0))
        keys.append(key)
    motion = unreal.AtlasFirstPersonMotion()
    motion.set_editor_property("walk", keys)
    rule = unreal.AtlasEquipmentOwnerPresentationRule()
    rule.set_editor_property("style", style)
    if slot:
        tag = unreal.GameplayTag()
        if (not tag.import_text('(TagName="' + slot + '")') or
                not unreal.GameplayTagLibrary.is_gameplay_tag_valid(tag)):
            raise ValueError("Choose an existing equipment slot.")
        rule.set_editor_property("equipment_slot", tag)
    rule.set_editor_property("first_person_motion", "WalkCycle")
    cls = unreal.AtlasFirstPersonViewProfile if view_tuning else unreal.AtlasEquipmentPresentationProfile
    factory = unreal.DataAssetFactory()
    factory.set_editor_property("data_asset_class", cls)
    profile = unreal.AssetToolsHelpers.get_asset_tools().create_asset(
        name, folder, cls, factory)
    if profile is None:
        raise RuntimeError("Could not create the presentation profile.")
    profile.set_editor_property("rig_id", rig_id)
    profile.set_editor_property("animation_free", animation_free)
    profile.set_editor_property("supported_skeletons", list(skeletons))
    profile.set_editor_property("first_person_motions", {unreal.Name("WalkCycle"): motion})
    profile.set_editor_property("rules", [rule])
    if view_tuning:
        # These two values affect the compatible rig as a whole, independently of the style filter.
        profile.set_editor_property("sprint_resume_delay", 0.3)
        profile.set_editor_property("gait_blend_scale", 0.85)
    entry = unreal.AtlasEquipmentPresentationContributionEntry()
    entry.set_editor_property("actor_class", target)
    entry.set_editor_property("profile", profile)
    entry.set_editor_property("priority", priority)
    action_type = unreal.load_class(None, "/Script/AtlasEquipment.AtlasGameFeatureAction_AddEquipmentPresentation")
    action = unreal.new_object(action_type, outer=feature)
    action.set_editor_property("Contributions", [entry])
    feature.set_editor_property("actions", [*feature.get_editor_property("actions"), action])
    return profile, feature
