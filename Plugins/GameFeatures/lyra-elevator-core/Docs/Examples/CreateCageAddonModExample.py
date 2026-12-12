# Copyright Callback LLP. All Rights Reserved.
import importlib.util
from pathlib import Path


def owner():
    spec = importlib.util.spec_from_file_location('_capability', Path(__file__).with_name('CapabilityModStarter.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def plan_addition(plugin_name, name):
    return owner().capability_plan(plugin_name, name, "cage")


def draft_addition(plugin_name, name, content_id):
    return owner().draft_capability(plugin_name, name, content_id, "cage")


def addition_actions(feature, assets, content_id):
    return owner().capability_actions(feature, assets, content_id, "cage")


def populate_template(plugin_name, content_id):
    return owner().populate_cage(plugin_name, content_id)
