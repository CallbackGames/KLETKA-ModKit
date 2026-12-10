# Copyright Callback LLP. All Rights Reserved.
"""Shared editor import for starter audio. Keep an existing recording on retries."""
from array import array
import math
import os
from pathlib import Path
import sys
import tempfile
import wave

import unreal


def write_three_tones(stream):
    rate = 22050
    samples = array("h")
    # Three original tones with a short attack/release let the author recognize playback.
    for frequency in (330, 440, 550):
        for frame in range(rate // 2):
            t = frame / rate
            envelope = min(1.0, t * 80, (0.5 - t) * 12)
            samples.append(int(6000 * envelope * math.sin(2 * math.pi * frequency * t)))
    if sys.byteorder != "little":
        samples.byteswap()
    with wave.open(stream, "wb") as recording:
        recording.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        recording.writeframes(samples.tobytes())


def create_recording(folder, plugin_name, tools, name="S_ExampleRecording"):
    plugin = unreal.PluginBlueprintLibrary.get_plugin_base_dir(plugin_name)
    source = Path(unreal.Paths.convert_relative_path_to_full(plugin)) / "SourceArt" / "Audio" / (name + ".wav")
    if not source.is_file():
        source.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=source.parent) as staging:
            temporary = Path(staging) / source.name
            with temporary.open("wb") as stream:
                write_three_tones(stream)
            try:
                # Publish only a complete file and never overwrite an author's existing recording.
                if os.name == "nt":
                    temporary.rename(source)
                else:
                    os.link(temporary, source)
            except FileExistsError:
                if not source.is_file():
                    raise
    task = unreal.AssetImportTask()
    task.filename = str(source)
    task.destination_path = folder
    task.automated = True
    task.save = False
    tools.import_asset_tasks([task])
    return next((asset for asset in task.get_objects() if isinstance(asset, unreal.SoundWave)), None)
