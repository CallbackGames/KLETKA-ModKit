# Copyright (c) 2026-2027 Callback LLP
# SPDX-License-Identifier: MIT
import copy
import json
from pathlib import Path
import runpy
import tempfile
import unittest

core = runpy.run_path(str(Path(__file__).with_name("ModPlaytest.py")))


class Profiles(unittest.TestCase):
    def test_compare(self):
        mod = dict(ContentId="demo.a", Version="1", Platform="Win64", Receipts={"Win64": "a" * 64})
        first = dict(Format="AtlasTestProfile/1", Mods=[mod], Target="demo.a", Platform="Win64")
        other = copy.deepcopy(first)
        self.assertEqual(core["differences"](first, other), [])
        for field in ("Requires", "Entitlement"):
            other["Mods"][0][field] = ["demo.required"]
            for left, right in ((first, other), (other, first)):
                self.assertIn("requirements changed", core["differences"](left, right)[0])
            del other["Mods"][0][field]
        other["Mods"][0]["Receipts"]["Win64"] = "b" * 64
        self.assertIn("different package receipt", core["differences"](first, other)[0])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "plan.json"
            path.write_text(json.dumps(first), encoding="utf-8")
            self.assertEqual(core["read_profile"](path), first)
            first["Mods"].append(dict(mod, ContentId="Demo.A"))
            path.write_text(json.dumps(first), encoding="utf-8")
            with self.assertRaises(ValueError):
                core["read_profile"](path)

    def test_scenarios(self):
        scenarios = core["scenarios_for"]
        self.assertEqual(scenarios(dict(multiplayerScope="OfflineOnly")), ["Single"])
        self.assertIn("HostOnly", scenarios(dict(network=dict(bCosmeticOnly=True))))
        self.assertNotIn("HostOnly", scenarios(dict(network=dict(bCosmeticOnly=True, bClientRequired=True))))
        self.assertIn("MissingDependency", scenarios(dict(dependencies=["demo.b"])))


if __name__ == "__main__":
    unittest.main()
