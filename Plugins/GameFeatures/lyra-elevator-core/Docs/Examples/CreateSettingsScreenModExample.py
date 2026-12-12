# Copyright Callback LLP. All Rights Reserved.
"""Create an editable local settings screen with the host theme and a CommonUI Back action."""
import unreal


def plan_addition(plugin_name, name):
    folder = 'UI/Settings/' + name + '/'
    return dict(assets=[folder + value for value in ['W_ActionButton', 'W_Settings']])


def draft_addition(plugin_name, name, content_id):
    folder = '/' + plugin_name + '/UI/Settings/' + name
    if unreal.EditorAssetLibrary.does_directory_have_assets(folder):
        raise ValueError('Choose an empty destination folder.')
    ui = unreal.AtlasUIAuthoringLibrary
    tools = unreal.AssetToolsHelpers.get_asset_tools()

    def widget(name, parent):
        factory = unreal.WidgetBlueprintFactory()
        factory.set_editor_property('parent_class', parent)
        result = tools.create_asset(name, folder, unreal.WidgetBlueprint, factory)
        if not result:
            raise RuntimeError('Could not create ' + name)
        return result

    def compile_tree(bp, root):
        if not ui.set_designer_root(bp, root) or not unreal.BlueprintEditorLibrary.compile_blueprint(bp):
            raise RuntimeError('Could not compile ' + bp.get_name())

    button = widget('W_ActionButton', unreal.AtlasBoundActionButton)
    row = ui.create_designer_widget(button, unreal.HorizontalBox, 'ActionContent')
    glyph = ui.create_designer_widget(button, unreal.CommonActionWidget, 'InputActionWidget')
    row.add_child_to_horizontal_box(glyph)
    action_text = ui.create_designer_widget(button, unreal.AtlasUITextBlock, 'Text_ActionName')
    action_text.set_text_style_tag(tag('UI.Text.Body'))
    row.add_child_to_horizontal_box(action_text)
    compile_tree(button, row)

    screen = widget('W_Settings', unreal.AtlasUIActivatableWidget)
    root = ui.create_designer_widget(screen, unreal.VerticalBox, 'Settings')
    label = ui.create_designer_widget(screen, unreal.AtlasUITextBlock, 'SettingLabel')
    label.set_text_style_tag(tag('UI.Text.Body'))
    label.set_text('Mod hints')
    section = ui.create_designer_widget(screen, unreal.ExpandableArea, 'ShowHints')
    root.add_child_to_vertical_box(section)
    detail = ui.create_designer_widget(screen, unreal.AtlasUITextBlock, 'HintText')
    detail.set_text_style_tag(tag('UI.Text.Body'))
    detail.set_text('Use Back to close this screen and return to the game.')
    if (not ui.set_designer_root(screen, root)
            or not ui.attach_designer_slot(screen, section, 'Header', label)
            or not ui.attach_designer_slot(screen, section, 'Body', detail)):
        raise RuntimeError('Could not connect the expandable hints panel.')
    spacer = ui.create_designer_widget(screen, unreal.Spacer, 'ActionBarSpacing')
    fill = unreal.SlateChildSize()
    fill.set_editor_property('size_rule', unreal.SlateSizeRule.FILL)
    root.add_child_to_vertical_box(spacer).set_size(fill)
    hints = ui.create_designer_widget(screen, unreal.CommonBoundActionBar, 'ActionBar')
    hints.set_editor_property('action_button_class', button.generated_class())
    root.add_child_to_vertical_box(hints)
    compile_tree(screen, root)
    defaults = unreal.get_default_object(screen.generated_class())
    defaults.set_editor_property('is_back_handler', True)
    defaults.set_editor_property('is_back_action_displayed_in_action_bar', True)
    defaults.set_editor_property('default_input_mode', unreal.AtlasUIInputMode.MENU)
    return [button, screen]


def tag(name):
    value = unreal.GameplayTag()
    if not value.import_text('(TagName="' + name + '")'):
        raise RuntimeError('Missing gameplay tag ' + name)
    return value


def addition_actions(feature, assets, content_id):
    screen = assets[-1]
    layout = unreal.AtlasHUDLayoutRequest()
    layout.set_editor_property('layout_class', screen.generated_class())
    layout.set_editor_property('layer_id', tag('UI.Layer.GameMenu'))
    action = unreal.new_object(unreal.AtlasGameFeatureAction_AddWidgets, outer=feature)
    action.set_editor_property('layout', [layout])
    return [action]


def populate_template(plugin_name, content_id):
    feature = unreal.load_asset('/' + plugin_name + '/' + plugin_name)
    if not feature or feature.get_editor_property('actions'):
        raise RuntimeError('Choose a new screen mod.')
    assets = draft_addition(plugin_name, 'ExampleSettings', content_id)
    feature.set_editor_property("actions", addition_actions(feature, assets, content_id))
    assets.append(feature)
    for asset in assets:
        if not unreal.EditorAssetLibrary.save_loaded_asset(asset, False):
            raise RuntimeError('Could not save ' + asset.get_path_name())
    return {'plugin': plugin_name, 'id': content_id, 'assets': [a.get_path_name() for a in assets]}
