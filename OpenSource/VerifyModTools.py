# Copyright Callback LLP. All Rights Reserved.
"""Compare review copies with the exact installed tool bytes in the SDK inventory."""
import hashlib
import json
from pathlib import Path


# Keep the allowlist independent of directory contents. Never export editor or store adapters.
TOOLS = {
    "ModDoctor": ("Tools/ModValidator.py",),
    "ModPlaytest": ("Tools/ModPlaytest.py",),
    "ModPublisher": ("Tools/ModPublisher.py",),
    "ModUpdater": ("modkit_update.py", "Update-ModKit.ps1"),
}
# Entrypoints are verified in place. Only the files above get review copies.
ADAPTERS = ("Tools/ModDoctor.py", "Tools/CookContentMod.py", "Tools/ExportContentModSource.py",
            "Tools/PrepublishChecks.py", "Tools/PlaytestTools.py", "Tools/PublishContentMod.py",
            "Tools/WizardStoreUpload.py", "Tools/ContentModWorkflow.py")
CODE = tuple(source for group in TOOLS.values() for source in group)
LICENSE = "Legal/ModTools/LICENSE.txt"
NOTICE = "Legal/ModTools/NOTICE.txt"
# Pin the approved grant and file list independently of a regenerated SDK manifest.
APPROVED = {
    LICENSE: "c36c2a4c9918e4dca3d8c69c60cc5ee0766a08099867d0496d26891c333dc0d6",
    NOTICE: "7d23175f096a7c6949169174c794b834e2702cfe1f5bba728c74a6d77156deb3",
}
INSTALLED = CODE + ADAPTERS + tuple(APPROVED)
HEADER = [b"# Copyright (c) 2026-2027 Callback LLP", b"# SPDX-License-Identifier: MIT"]
SUPPORT = ("README.txt", "CHANGELOG.txt", "Test.py")


def inventory(read):
    manifest = json.loads(read("Config/ModKitReleaseManifest.json"))
    entries = {item["Path"]: item for item in manifest["Files"]}
    installed = {}
    for source in INSTALLED:
        if source not in entries:
            raise ValueError("Missing SDK tool " + source)
        data = read(source)
        if len(data) != entries[source]["Size"] or hashlib.sha256(data).hexdigest() != entries[source]["Sha256"]:
            raise ValueError("Tool differs from SDK manifest " + source)
        if source in APPROVED and hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest() != APPROVED[source]:
            raise ValueError("Unapproved Mod tools notice " + source)
        if source in CODE and data.splitlines()[:2] != HEADER:
            raise ValueError("Missing Mod tools MIT header " + source)
        installed[source] = data
    files = {}
    for name, sources in TOOLS.items():
        directory = "OpenSource/" + name + "/"
        files[directory + "LICENSE.txt"] = installed[LICENSE]
        lines = ["SDK " + manifest["ReleaseVersion"], ""]
        for source in sources:
            files[directory + Path(source).name] = installed[source]
            lines.append(entries[source]["Sha256"] + "  " + source)
        files[directory + "VERSION.txt"] = ("\n".join(lines) + "\n").encode("utf-8")
    return files


def verify(root):
    expected = inventory(lambda name: (root / name).read_bytes())
    for name, data in expected.items():
        if (root / name).read_bytes() != data:
            raise ValueError("Review copy differs from SDK " + name)
    for name in TOOLS:
        folder = root / "OpenSource" / name
        if (folder / "Test.py").read_bytes().splitlines()[:2] != HEADER:
            raise ValueError("Missing Mod tools MIT header " + name + "/Test.py")
        wanted = {Path(p).name for p in expected if Path(p).parent.name == name} | set(SUPPORT)
        actual = {p.name for p in folder.iterdir() if p.is_file()}
        if actual != wanted or any(not (folder / f).stat().st_size for f in SUPPORT):
            raise ValueError("Unexpected or missing project files in " + name)
    return list(TOOLS)


if __name__ == "__main__":
    print("Verified", ", ".join(verify(Path(__file__).resolve().parents[1])))
