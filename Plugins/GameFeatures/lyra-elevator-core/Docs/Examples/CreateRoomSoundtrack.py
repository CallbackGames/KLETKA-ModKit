# Copyright Callback LLP. All Rights Reserved.
from pathlib import Path
import runpy


def draft_addition(folder, name):
    create = runpy.run_path(str(Path(__file__).with_name("CreateBiomeSoundtrack.py")))["create_definition"]
    return create(folder, name, True)


def populate_template(plugin_name, content_id):
    create = runpy.run_path(str(Path(__file__).with_name("CreateBiomeSoundtrack.py")))["create_template"]
    return create(plugin_name, content_id, True)
