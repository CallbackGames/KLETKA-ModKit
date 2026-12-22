# Copyright Callback LLP. All Rights Reserved.
"""Create a mod-owned gameplay vehicle and register it at the Greenhouse spawn site."""
import unreal


def plan_addition(plugin_name, name):
    folder = 'World/Vehicles/' + name + '/'
    return dict(assets=[folder + value for value in [
        'Visuals/SK_Chassis', 'Visuals/SKM_Chassis', 'DA_RoadCar', 'Physics/PA_Chassis',
        'Interaction/IO_VehicleSeat', 'Interaction/IP_Vehicle', 'B_PlayerCar']])


def check_addition(feature):
    target = unreal.LeVehicleContentLibrary.get_player_vehicle_target(unreal.LePlayerVehicleSpawnSite.GREENHOUSE)
    for action in feature.get_editor_property('actions'):
        if isinstance(action, unreal.AtlasGameFeatureAction_AddActorPlacements):
            for rule in action.get_editor_property('rules'):
                if (target and rule.get_editor_property('target_placement_id').export_text() == target[0].export_text()
                        and rule.get_editor_property('operation') == unreal.AtlasActorPlacementOperation.REPLACE):
                    raise ValueError('This mod already replaces the Greenhouse car. Edit its existing placement rule.')


def draft_addition(plugin_name, name, content_id):
    folder = '/' + plugin_name + '/World/Vehicles/' + name
    if unreal.EditorAssetLibrary.does_directory_have_assets(folder):
        raise ValueError('Choose an empty destination folder.')
    prototype = unreal.load_asset('/Engine/EngineMeshes/SkeletalCube')
    target = unreal.LeVehicleContentLibrary.get_player_vehicle_target(unreal.LePlayerVehicleSpawnSite.GREENHOUSE)
    if not prototype or not target:
        raise RuntimeError('The engine chassis mesh or Greenhouse vehicle target is unavailable.')
    tools = unreal.AssetToolsHelpers.get_asset_tools()
    # The editor's skeletal cube is absent from the game's cooked release. Own both
    # packages so the DLC can cook and mount on an unmodified player installation.
    skeleton = tools.duplicate_asset('SK_Chassis', folder + '/Visuals', prototype.get_editor_property('skeleton'))
    mesh = tools.duplicate_asset('SKM_Chassis', folder + '/Visuals', prototype)
    if not skeleton or not mesh:
        raise RuntimeError('Could not create the starter chassis mesh and skeleton.')
    mesh.call_method('SetSkeleton', args=(skeleton,))
    factory = unreal.DataAssetFactory()
    factory.set_editor_property('data_asset_class', unreal.AtlasVehicleDefinition)
    tuning = tools.create_asset('DA_RoadCar', folder, unreal.AtlasVehicleDefinition, factory)
    if not tuning or not unreal.AtlasVehicleAuthoringLibrary.apply_vehicle_preset(tuning, unreal.AtlasVehiclePreset.ROAD_CAR):
        raise RuntimeError('Could not create the road-car tuning.')
    tuning.set_editor_property('use_network_physics', False)
    physics = unreal.AtlasVehicleAuthoringLibrary.create_box_chassis(folder + '/Physics/PA_Chassis', mesh, unreal.Vector(200, 100, 40))
    if not physics:
        raise RuntimeError('Could not build the mod-owned chassis collision.')
    factory = unreal.BlueprintFactory()
    factory.set_editor_property('parent_class', unreal.AtlasGameplayVehiclePawn)
    car = tools.create_asset('B_PlayerCar', folder, unreal.Blueprint, factory)
    if not car:
        raise RuntimeError('Could not create the gameplay vehicle Blueprint.')
    subsystem = unreal.get_engine_subsystem(unreal.SubobjectDataSubsystem)
    handles = subsystem.k2_gather_subobject_data_for_blueprint(car)
    _, error = subsystem.add_new_subobject(unreal.AddNewSubobjectParams(
        parent_handle=handles[0], new_class=unreal.AtlasVehicleSeatInteractionComponent, blueprint_context=car))
    if str(error):
        raise RuntimeError(str(error))
    if not unreal.BlueprintEditorLibrary.compile_blueprint(car):
        raise RuntimeError('Could not compile the gameplay vehicle Blueprint.')
    defaults = unreal.get_default_object(car.generated_class())
    driver = unreal.AtlasVehicleSeat()
    if not driver.import_text('(bDriver=True,RelativeTransform=(Translation=(X=0,Y=0,Z=65)))'):
        raise RuntimeError('Could not create the driver seat.')
    defaults.set_editor_property('seats', [driver])
    option_factory = unreal.DataAssetFactory()
    option_factory.set_editor_property('data_asset_class', unreal.AtlasInteractionOption)
    option = tools.create_asset('IO_VehicleSeat', folder + '/Interaction', unreal.AtlasInteractionOption, option_factory)
    option.set_editor_property('default_display_text', 'Enter / exit vehicle')
    defaults.set_editor_property('seat_interaction_option_id', option.get_effective_option_id())
    defaults.set_editor_property('enter_vehicle_text', 'Enter vehicle')
    defaults.set_editor_property('exit_vehicle_text', 'Exit vehicle')
    execution = option.get_editor_property('execution')
    if not execution.import_text('/Script/AtlasInteraction.AtlasInteractionActionExecution(Endpoint=Target,Action=(TagName="Interaction.Operation.Vehicle.Seat"))'):
        raise RuntimeError('Could not bind the seat interaction.')
    option.set_editor_property('execution', execution)
    profile_factory = unreal.DataAssetFactory()
    profile_factory.set_editor_property('data_asset_class', unreal.AtlasInteractionProfile)
    profile = tools.create_asset('IP_Vehicle', folder + '/Interaction', unreal.AtlasInteractionProfile, profile_factory)
    profile.set_editor_property('options', [option])
    defaults.get_component_by_class(unreal.AtlasInteractionTargetComponent).set_editor_property('interaction_profile', profile)
    chassis = defaults.get_component_by_class(unreal.SkeletalMeshComponent)
    chassis.set_skeletal_mesh_asset(mesh)
    chassis.set_physics_asset(physics, False)
    chassis.set_collision_profile_name('Vehicle')
    chassis.set_simulate_physics(True)
    movement = defaults.get_component_by_class(unreal.AtlasWheeledVehicleMovementComponent)
    movement.set_editor_property('definition', tuning)
    defaults.set_editor_property('replicates', True)
    defaults.set_editor_property('replicate_movement', True)
    return [skeleton, mesh, tuning, physics, option, profile, car]


def addition_actions(feature, assets, content_id):
    car = assets[-1]
    target = unreal.LeVehicleContentLibrary.get_player_vehicle_target(unreal.LePlayerVehicleSpawnSite.GREENHOUSE)
    rule = unreal.AtlasActorPlacementRule()
    rule.set_editor_property('target_placement_id', target[0])
    rule.set_editor_property('operation', unreal.AtlasActorPlacementOperation.REPLACE)
    rule.set_editor_property('actor_class', car.generated_class())
    action = unreal.new_object(unreal.AtlasGameFeatureAction_AddActorPlacements, outer=feature)
    action.set_editor_property('rules', [rule])
    return [action]


def populate_template(plugin_name, content_id):
    feature = unreal.load_asset('/' + plugin_name + '/' + plugin_name)
    if not feature or feature.get_editor_property('actions'):
        raise RuntimeError('Choose a new vehicle mod.')
    assets = draft_addition(plugin_name, 'ExampleVehicle', content_id)
    feature.set_editor_property("actions", addition_actions(feature, assets, content_id))
    assets.append(feature)
    for asset in assets:
        if not unreal.EditorAssetLibrary.save_loaded_asset(asset, False):
            raise RuntimeError('Could not save ' + asset.get_path_name())
    return {'plugin': plugin_name, 'id': content_id, 'assets': [a.get_path_name() for a in assets]}
