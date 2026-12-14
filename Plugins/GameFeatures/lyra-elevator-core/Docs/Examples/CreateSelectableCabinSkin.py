# Copyright Callback LLP. All Rights Reserved.
from pathlib import Path
import runpy


def owner():
    return runpy.run_path(str(Path(__file__).with_name("CreateElevatorUpgrade.py")))


def draft_addition(folder, name):
    return [owner()["definition"](folder, name, "skin")]


def populate_template(plugin_name, content_id):
    return owner()["populate_template"](plugin_name, content_id, "skin")
