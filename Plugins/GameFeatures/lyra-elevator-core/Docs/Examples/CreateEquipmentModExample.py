# Copyright Callback LLP. All Rights Reserved.
"""A craftable equipment kit using the installed player's Rifle presentation profile."""
from pathlib import Path
import runpy
import unreal


def item_recipe():
    return runpy.run_path(str(Path(__file__).with_name('CreateItemSurfaceModExample.py')))


def plan_addition(plugin_name, name):
    return item_recipe()['plan_addition'](plugin_name, name)


def draft_addition(plugin_name, name, content_id):
    assets = item_recipe()['draft_addition'](plugin_name, name, content_id, catalog_firearm=True)
    add_scrap(assets[2])
    return assets


def add_scrap(recipe):
    scrap = unreal.PrimaryAssetId()
    if not scrap.import_text('InventoryItem:item_CAD71364492DD50EC41C3FB3B28624FD'):
        raise RuntimeError('Invalid published Scrap ID.')
    if not unreal.AtlasInventoryModAuthoringLibrary.add_recipe_ingredient_id(recipe, 0, scrap):
        raise RuntimeError('Could not add the stock crafting alternative.')


def populate_template(plugin_name, content_id):
    result = item_recipe()['populate_template'](plugin_name, content_id, catalog_firearm=True)
    recipe = unreal.load_asset('/' + plugin_name + '/Inventory/Crafting/ExampleItem/DA_ExampleRecipe')
    add_scrap(recipe)
    if not unreal.EditorAssetLibrary.save_loaded_asset(recipe, False):
        raise RuntimeError('Could not save the equipment crafting input.')
    return result
