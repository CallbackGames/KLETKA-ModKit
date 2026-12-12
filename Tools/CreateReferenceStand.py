# Copyright Callback LLP. All Rights Reserved.
"""Build an unsaved example in a fresh map. See References/ReferenceGuide.txt."""
import unreal as ue


BODY = "/ElevatorCore/Characters/Cosmetics/Hero_00/Visuals/Skeletal/SKMP_Hero_00_"
POSE_FP = "/ElevatorCore/Characters/Player/Animations/A_Flashlight_FP_Idle"
POSE_WORLD = "/Game/Characters/Player/Mannequin/Animations/Locomotion/Unarmed/MM_Unarmed_Idle_Ready"


def create_stand(prop=None):
    if not ue.SystemLibrary.is_unattended():
        if ue.EditorLoadingAndSavingUtils.get_dirty_map_packages():
            raise RuntimeError("Save your current level before opening the reference stand.")
        if ue.EditorDialog.show_message(
                "Open the reference stand?",
                "This opens a new, unsaved level. Save it under your own name if you want to keep it.",
                ue.AppMsgType.YES_NO) != ue.AppReturnType.YES:
            return

    def load(path):
        asset = ue.load_asset(path)
        if not asset:
            raise RuntimeError("Missing SDK reference " + path)
        return asset

    cube = load("/Engine/BasicShapes/Cube")
    cylinder = load("/Engine/BasicShapes/Cylinder")
    rigs = [(label, load(BODY + part), load(pose), x)
            for label, part, pose, x in (("World", "Body", POSE_WORLD, -120),
                                         ("First person", "Body_FP", POSE_FP, 120))]
    for label, mesh, anim, x in rigs:
        if mesh.skeleton != anim.get_editor_property("skeleton"):
            raise RuntimeError(label + " reference mesh and pose use different skeletons.")
    world = ue.EditorLoadingAndSavingUtils.new_blank_map(False)
    if not world:
        raise RuntimeError("Could not open a new level.")
    world.get_world_settings().set_editor_property("force_no_precomputed_lighting", True)
    actors = ue.get_editor_subsystem(ue.EditorActorSubsystem)

    def spawn(kind, label, position, folder="Reference room"):
        actor = actors.spawn_actor_from_class(kind, ue.Vector(*position))
        if not actor:
            raise RuntimeError("Unable to spawn " + label)
        actor.set_actor_label(label)
        actor.set_folder_path(folder)
        return actor

    def block(label, center, size):
        obj = spawn(ue.StaticMeshActor, label, center)
        obj.static_mesh_component.set_static_mesh(cube)
        obj.set_actor_scale3d(ue.Vector(*(n / 100 for n in size)))

    # All measurements are example dimensions in cm, not fixed floor requirements.
    block("Floor 800 x 800", (0, 0, -10), (800, 800, 20))
    for sign in (-1, 1):
        block("Side wall", (390 * sign, 0, 150), (20, 800, 300))
        block("Exit wall", (230 * sign, 390, 150), (300, 20, 300))
        block("Prop shelf", (325 * sign, 20, 45), (80, 260, 90))
    block("Exit lintel 160 x 220 clear", (0, 390, 260), (160, 20, 80))
    block("Step 15 cm", (-120, 310, 7.5), (70, 65, 15))
    spawn(ue.PlayerStart, "Example start", (0, -260, 105))
    for cls in (ue.DirectionalLight, ue.SkyLight):
        light = spawn(cls, cls.__name__, (0, 0, 420))
        light.root_component.set_mobility(ue.ComponentMobility.MOVABLE)
        light.set_actor_rotation(ue.Rotator(pitch=-55, yaw=30), False)

    result = []
    for label, mesh, anim, x in rigs:
        model = spawn(ue.SkeletalMeshActor, label, (x, 30, 0), "Grip examples")
        model.set_actor_rotation(ue.Rotator(yaw=180), False)
        component = model.skeletal_mesh_component
        component.set_skeletal_mesh_asset(mesh)
        component.set_collision_enabled(ue.CollisionEnabled.NO_COLLISION)
        component.set_animation_mode(ue.AnimationMode.ANIMATION_SINGLE_NODE)
        # Setting the serialized animation data keeps the pose visible after a map save.
        data = component.get_editor_property("animation_data")
        data.set_editor_property("anim_to_play", anim)
        data.set_editor_property("saved_looping", True)
        data.set_editor_property("saved_playing", True)
        component.set_editor_property("animation_data", data)
        component.play_animation(anim, True)
        if component.get_bone_index("hand_r") < 0:
            raise RuntimeError(label + " does not contain hand_r")
        item = spawn(ue.StaticMeshActor, label + " prop", (x, 30, 100), "Grip examples")
        holder = item.static_mesh_component
        holder.set_mobility(ue.ComponentMobility.MOVABLE)
        holder.set_collision_enabled(ue.CollisionEnabled.NO_COLLISION)
        holder.set_static_mesh(prop or cylinder)
        rule = ue.AttachmentRule.SNAP_TO_TARGET
        if not item.attach_to_component(component, "hand_r", rule, rule, rule, False):
            raise RuntimeError("Unable to attach " + label + " prop")
        if not prop:
            item.set_actor_scale3d(ue.Vector(.045, .045, .24))
        result.append((model, item))
    actors.set_selected_level_actors([model for model, _ in result])
    ue.log("Reference stand opened. Frame the selected poses with F. Adjust each prop relative to hand_r.")
    return result


if __name__ == "__main__":
    selected = [a for a in ue.EditorUtilityLibrary.get_selected_assets() if isinstance(a, ue.StaticMesh)]
    if len(selected) > 1:
        raise RuntimeError("Select just one static mesh, or clear the selection to use the sample prop.")
    create_stand(selected[0] if selected else None)
