# Copyright (c) 2026-2027 Callback LLP
# SPDX-License-Identifier: MIT
import hashlib
from pathlib import Path
import runpy
import unittest

core = runpy.run_path(str(Path(__file__).with_name("ModPublisher.py")))


class Targets(unittest.TestCase):
    def test_existing_item(self):
        row = core["review_target"]({"42"}, "42", "42", "1", "abc", "1", "abc")
        self.assertTrue(row["Current"])
        panel = dict(Stores={"SteamWorkshop": row})
        choose = core["batch_targets"]
        self.assertEqual(choose(panel, {"SteamWorkshop": "42"}), [("SteamWorkshop", "42")])
        for item in ("", "43", "-1", str(2**64)):
            with self.assertRaises(ValueError):
                choose(panel, {"SteamWorkshop": item})
        self.assertTrue(core["review_target"]({"42"}, "43", "", "", "", "1", "")["Conflict"])

    def test_previous_store_keys(self):
        settings = {name: {"GameId": "123"} for name in core["STORE_LABELS"]}
        for store in settings:
            for platform in ("Linux", "Win64"):
                namespace = store + ":123:demo.door"
                if store == "SteamWorkshop" and platform == "Linux":
                    namespace += ":Linux"
                self.assertEqual(core["target_key"](settings, store, "demo.door", platform),
                                 hashlib.sha256(namespace.encode()).hexdigest())


if __name__ == "__main__":
    unittest.main()
