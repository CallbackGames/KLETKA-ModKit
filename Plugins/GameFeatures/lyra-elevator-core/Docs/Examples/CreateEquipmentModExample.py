# Copyright Callback LLP. All Rights Reserved.
"""A craftable equipment kit using the installed player's Rifle presentation profile."""
from pathlib import Path
import runpy
import unreal


def populate_template(plugin_name, content_id):
    item_recipe = runpy.run_path(str(Path(__file__).with_name('CreateItemSurfaceModExample.py')))
    result = item_recipe['populate_template'](plugin_name, content_id, catalog_firearm=True)
    recipe = unreal.load_asset('/' + plugin_name + '/Inventory/Crafting/ExampleItem/DA_ExampleRecipe')
    scrap = unreal.PrimaryAssetId()
    if not scrap.import_text('InventoryItem:item_CAD71364492DD50EC41C3FB3B28624FD'):
        raise RuntimeError('Invalid published Scrap ID.')
    if not unreal.AtlasInventoryModAuthoringLibrary.add_recipe_ingredient_id(recipe, 0, scrap):
        raise RuntimeError('Could not add the stock crafting alternative.')
    if not unreal.EditorAssetLibrary.save_loaded_asset(recipe, False):
        raise RuntimeError('Could not save the equipment crafting input.')
    return result
