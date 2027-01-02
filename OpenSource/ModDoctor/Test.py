# Copyright (c) 2026-2027 Callback LLP
# SPDX-License-Identifier: MIT
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest

script = Path(__file__).with_name("ModValidator.py")
rules = runpy.run_path(str(script))


class CheckSource(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        (self.root / "Content").mkdir()
        (self.root / "Content/Door.uasset").write_bytes(b"presence check only")
        (self.root / "Door.uplugin").write_text(json.dumps(
            dict(CanContainContent=True, ExplicitlyLoaded=True)), encoding="utf-8")
        self.mod = dict(contentId="demo.door", release=dict(version="1.0"),
                        package=dict(pluginName="Door", contentClass="CreatorContent",
                                     runtimeFormat="GameFeaturePlugin", artifacts={"Win64": {}},
                                     dependencies=["demo.key@1"]))

    def check(self, code):
        (self.root / "ams_manifest.json").write_text(json.dumps(self.mod), encoding="utf-8")
        output = subprocess.run([sys.executable, "-I", "-B", str(script), str(self.root)],
                                capture_output=True, check=False)
        self.assertEqual(output.returncode, code, output.stderr)
        self.assertEqual(json.loads(output.stdout), rules["validate"](self.root))
        return json.loads(output.stdout)

    def test_exact_dependency(self):
        self.assertEqual(self.check(0)["dependencies"], {"demo.key": "1"})
        self.mod["package"]["dependencies"].append("DEMO.key@2")
        self.assertEqual(self.check(1)["stage"], "Dependencies")

    def test_identity_and_missing_asset(self):
        (self.root / "Content/Door.uasset").unlink()
        self.assertEqual(self.check(1)["stage"], "Files")
        self.mod["package"]["pluginName"] = "Other"
        self.assertEqual(self.check(1)["stage"], "Manifest")


if __name__ == "__main__":
    unittest.main()
