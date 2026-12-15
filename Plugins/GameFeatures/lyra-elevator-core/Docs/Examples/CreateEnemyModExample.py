# Copyright Callback LLP. All Rights Reserved.
import importlib.util
from pathlib import Path

def owner():
    spec = importlib.util.spec_from_file_location("_owner_entity_starter", Path(__file__).with_name("EntityModStarter.py"))
    recipe = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(recipe)
    return recipe


def plan_addition(plugin_name, name):
    return owner().entity_plan(plugin_name, name, "Enemy")


def draft_addition(plugin_name, name, content_id, preset=None):
    return owner().draft_entity(plugin_name, content_id, "Enemy", preset=preset, name=name)


def addition_actions(feature, assets, content_id):
    return owner().entity_actions(feature, assets, content_id, "Enemy")


def populate_template(plugin_name, content_id, preset="ground_biped"):
    return owner().populate_entity(plugin_name, content_id, "Enemy", preset)
