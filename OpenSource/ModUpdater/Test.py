# Copyright (c) 2026-2027 Callback LLP
# SPDX-License-Identifier: MIT
import hashlib
import json
from pathlib import Path
import runpy
import tempfile
import unittest
import zipfile

u = runpy.run_path(str(Path(__file__).with_name("modkit_update.py")))


class Update(unittest.TestCase):
    def test_update_and_rollback(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "kit"
            mod = root / "Plugins/GameFeatures/MyDoor/Door.uplugin"
            mod.parent.mkdir(parents=True)
            mod.write_bytes(b"author file")
            tool = root / "Tools/demo.py"

            def install(version):
                path = Path(temp) / (version + ".zip")
                data = version.encode()
                row = dict(Path="Tools/demo.py", Size=len(data), Sha256=hashlib.sha256(data).hexdigest())
                manifest = json.dumps(dict(DistributionKind="BlueprintBinary", FileCount=1, Files=[row])).encode()
                with zipfile.ZipFile(path, "w") as archive:
                    archive.writestr(u["MANIFEST"], manifest)
                    archive.writestr(row["Path"], data)
                asset = dict(kind="BlueprintBinary", file=path.name, **u["fingerprint"](path),
                             release_manifest_sha256=hashlib.sha256(manifest).hexdigest())
                u["install"](root, path, asset, version)

            install("first")
            install("second")
            self.assertEqual(tool.read_bytes(), b"second")
            u["rollback"](root)
            self.assertEqual(tool.read_bytes(), b"first")
            tool.write_bytes(b"user edit")
            with self.assertRaisesRegex(ValueError, "Locally changed"):
                install("third")
            self.assertEqual(tool.read_bytes(), b"user edit")
            self.assertEqual(mod.read_bytes(), b"author file")


if __name__ == "__main__":
    unittest.main()
