# Copyright Callback LLP. All Rights Reserved.
"""Seed editable item grips from the same stock rig supplied with both ModKit editions."""

import unreal


_BODY = "/ElevatorCore/Characters/Cosmetics/Hero_00/Visuals/Skeletal/SKMP_Hero_00_Body"
_LOCOMOTION = "/Game/Characters/Player/Mannequin/Animations/Locomotion/"


def _placement(x, y, z, roll=0, pitch=0, yaw=0):
    return unreal.Transform(location=unreal.Vector(x, y, z),
                            rotation=unreal.Rotator(roll=roll, pitch=pitch, yaw=yaw))


def _load(path):
    asset = unreal.load_asset(path)
    if not asset:
        raise RuntimeError(f"Missing grip reference {path}. Check the ModKit installation.")
    return asset


def apply_grip_presets(visual, throwable, catalog_firearm):
    """Configure a new World Presentation fragment and return its initial equipment style."""
    settings = visual.get_editor_property("visual_settings")
    if settings.get_editor_property("grip_presets"):
        raise RuntimeError("The item already has grip presets. Edit them in World Presentation.")

    body = _load(_BODY)
    arms = _load(_BODY + "_FP")
    # Use poses present in the shipping game's cooking base as well as both SDKs.
    single = _load(_LOCOMOTION + "Unarmed/MM_Unarmed_Idle_Ready")
    double = _load(_LOCOMOTION + "Rifle/Crouch/MM_Rifle_Crouch_Entry")
    if body.skeleton != arms.skeleton or any(
            clip.get_editor_property("skeleton") != body.skeleton for clip in (single, double)):
        raise RuntimeError("The reference hands, preview body and grip animations must share a skeleton.")

    presets = []
    selected = "Throwable" if throwable else "Rifle" if catalog_firearm else "Small Object"
    styles = {}

    def add(name, style, item, *, world=None, two_hands=False):
        preset = unreal.AtlasItemGripPreset()
        preset.set_editor_property("name", name)
        preset.set_editor_property("style", style)
        preset.set_editor_property("first_person", item)
        preset.set_editor_property("third_person", world or unreal.Transform())
        pose = double if two_hands else single
        preset.set_editor_property("preview_animation", pose)
        if name != "Custom":
            # Measured palm centres in component space at frame zero. The idle arm points
            # down and the rifle arm points forward. Rotate both into camera space (+X).
            palm = unreal.Vector(-17, 24.5, 138) if two_hands else unreal.Vector(-23.5, -1.7, 80)
            hand = _placement(0, 0, 0, roll=0 if two_hands else -90, yaw=-90)
            hand.translation = item.translation - unreal.MathLibrary.transform_location(hand, palm)
            preset.set_editor_property("hand_transform", hand)
            preset.set_editor_property("hand_mesh", arms)
            preset.set_editor_property("hand_animation", pose)
            preset.set_editor_property("freeze_hand_pose", True)
        presets.append(preset)
        styles[name] = style

    # Stock grip angles, framed for a grip-centred pivot rather than the original
    # weapon mesh origins. Keep the pivot in frame at 90° horizontal FOV through 21:9.
    add("Small Object", "Utility", _placement(30, 17, -10))
    add("Throwable", "Thrown", _placement(28, 17, -9, -24, -10, -10),
        world=_placement(0, 0, 0, pitch=90, yaw=90))
    add("Knife", "Melee", _placement(33, 21, -11, -4, -30, -20))
    add("One-Handed", "Melee", _placement(33, 20, -12, 0, -14, -12))
    add("Two-Handed", "Melee", _placement(25, 16, -9, -4, -8, -14), two_hands=True)
    add("Pistol", "Pistol", _placement(33, 17, -10, 0, 2, -5))
    add("Rifle", "Rifle", _placement(26, 15, -9, -6, 4, -5), two_hands=True)
    add("Flashlight", "Utility", _placement(38, 22, -12, 0, 2, -12))
    add("Custom", "None", _placement(30, 17, -10))

    settings.set_editor_property("grip_presets", presets)
    settings.set_editor_property("grip", selected)
    settings.set_editor_property("show_player_hands", True)
    settings.set_editor_property("preview_character", body)
    settings.set_editor_property("right_socket", "weapon_r")
    settings.set_editor_property("left_socket", "weapon_l")
    settings.set_editor_property("right_role", "MainHand")
    settings.set_editor_property("left_role", "OffHand")
    visual.set_editor_property("visual_settings", settings)
    return styles[selected]
