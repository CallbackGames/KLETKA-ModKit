# Copyright Callback LLP. All Rights Reserved.
"""Call add_rest_period on your own Game Feature Data and save after reviewing it."""
import unreal


def add_rest_period(feature, seconds=37, priority=101):
    """Add one independently removable rule for the Doomed mode."""
    if not isinstance(feature, unreal.GameFeatureData):
        raise TypeError("Select your mod's Game Feature Data")
    if type(seconds) is not int or not 1 <= seconds <= 10000:
        raise ValueError("Rest seconds must be a positive whole number up to 10000")
    action_class = unreal.load_class(None, "/Script/ArenaCoreContent.ArGameFeatureAction_AddRules")
    edit_class = unreal.load_class(None, "/Script/ArenaCoreContent.ArRoundEdit")
    if not action_class or not edit_class:
        raise RuntimeError("Enable the ArenaCore authoring plugin in the ModKit")
    actions = list(feature.get_editor_property("actions"))
    if any(entry and entry.get_class() == action_class for entry in actions):
        raise ValueError("An arena action already exists. Edit its Changes list in the asset editor.")
    action = unreal.new_object(action_class, outer=feature)
    action.set_editor_property("priority", priority)
    edit = unreal.new_object(edit_class, outer=action)
    edit.set_editor_property("setting", unreal.ArRoundSetting.REST_SECONDS)
    edit.set_editor_property("value", seconds)
    action.set_editor_property("changes", [edit])
    feature.set_editor_property("actions", actions + [action])
    return action
