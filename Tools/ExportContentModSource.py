# Copyright Callback LLP. All Rights Reserved.
"""Export an uncooked, content-only Game Feature for the studio's platform cooker."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import runpy
import stat
import tempfile
import zipfile


_rules = runpy.run_path(str(Path(__file__).with_name("ModValidator.py")))
MEDIA_SUFFIXES = _rules["MEDIA_SUFFIXES"]
source_file = _rules["source_file"]
validate_identity = _rules["validate_identity"]


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def preview(plugin):
    plugin = Path(plugin).resolve(strict=True)
    if plugin.suffix != ".uplugin":
        raise ValueError("Select the source .uplugin.")
    root = plugin.parent
    validate_identity(plugin.stem, json.loads(plugin.read_text(encoding="utf-8-sig")),
                      json.loads((root / "ams_manifest.json").read_text(encoding="utf-8-sig")))
    workflow = runpy.run_path(str(Path(__file__).with_name("ContentModWorkflow.py")))
    skipped = []
    fingerprint = workflow["source_fingerprint"](plugin, skipped=skipped)
    for name in fingerprint:
        src = root / name
        if (not source_file(name, plugin.stem) or src.resolve() != src or
                any(p.stat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
                    for p in [src, *src.parents] if os.name == "nt" and p.is_relative_to(root))):
            raise ValueError("Unsupported source file or link: " + name)
    if not any(n.startswith("Content/") and n.endswith(".uasset") for n in fingerprint):
        raise ValueError("Save the Game Feature's content before exporting.")
    return {"Included": fingerprint, "Skipped": sorted(skipped)}


def export(plugin, output, *, expected=None):
    plugin = Path(plugin).resolve(strict=True)
    root = plugin.parent
    output = Path(output).resolve()
    if output.is_relative_to(root) or output.exists():
        raise ValueError("Choose a new ZIP path outside the source plugin.")
    workflow = runpy.run_path(str(Path(__file__).with_name("ContentModWorkflow.py")))
    fingerprint = preview(plugin)["Included"]
    if expected is not None and expected != fingerprint:
        raise ValueError("Source changed since preview. Check the files again.")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        archive = Path(temp) / "source.zip"
        with zipfile.ZipFile(archive, "x", compression=zipfile.ZIP_DEFLATED) as z:
            for name in sorted(fingerprint):
                entry = zipfile.ZipInfo(name)
                entry.compress_type = zipfile.ZIP_DEFLATED
                entry.external_attr = (stat.S_IFREG | 0o644) << 16
                written = hashlib.sha256()
                with z.open(entry, "w", force_zip64=True) as target, (root / name).open("rb") as src:
                    for block in iter(lambda: src.read(1024 * 1024), b""):
                        target.write(block)
                        written.update(block)
                if written.hexdigest() != fingerprint[name]:
                    raise ValueError("Source changed during export: " + name)
        if fingerprint != workflow["source_fingerprint"](plugin):
            raise ValueError("Source changed during export. Save the mod and retry.")
        # Refuse to overwrite another completed export, including concurrent invocations.
        if os.name == "nt":
            archive.rename(output)
        else:
            os.link(archive, output)
    return digest(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plugin", type=Path, required=True)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--output", type=Path)
    action.add_argument("--preview", action="store_true")
    args = parser.parse_args()
    if args.preview:
        print(json.dumps(preview(args.plugin), indent=2))
    else:
        print(export(args.plugin, args.output), args.output)
