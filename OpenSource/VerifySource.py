"""Compare a clean GitHub checkout with the Lua bundle in the ModKit release."""
import hashlib
import io
import json
from pathlib import Path, PurePosixPath, PureWindowsPath
import stat
import zipfile


PLUGIN = "AtlasLuaFramework"
ARCHIVE = f"Legal/{PLUGIN}-source.zip"
MIRROR = f"OpenSource/{PLUGIN}"
INSTALLED = f"Plugins/Framework/{PLUGIN}"
NOTICES = ("LICENSE.txt", "ThirdParty/Lua/LICENSE.txt", "ThirdParty/Lua/UPSTREAM.txt")
MODULES = ("AtlasLuaFrameworkRuntime", "AtlasLuaFrameworkEditor")


def match(data, entry):
    if len(data) != entry["Size"] or hashlib.sha256(data).hexdigest() != entry["Sha256"]:
        raise ValueError("Size or SHA-256 mismatch for " + entry["Path"])


def source_files(data):
    """Read only the declared integration and Lua sources. Never extract paths from a ZIP."""
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        names = archive.namelist()
        if len(names) != len({n.casefold() for n in names}) or "Sources.json" not in names:
            raise ValueError("Missing or duplicate Lua source inventory")
        for item in archive.infolist():
            path = PurePosixPath(item.filename)
            parts = item.filename.split("/")
            if (item.is_dir() or stat.S_ISLNK(item.external_attr >> 16)
                    or any(c in item.filename for c in '\\:*?"<>|[]!#\r\n')
                    or any(not part or part.startswith(".") or part.endswith((".", " "))
                           or PureWindowsPath(part).is_reserved() for part in parts)):
                raise ValueError("Unsafe Lua source path " + item.filename)
            if item.filename in ("Sources.json", PLUGIN + ".uplugin", "LICENSE.txt", "SOURCE-DISTRIBUTION.txt"):
                continue
            if (not item.filename.startswith(tuple(f"Source/{m}/" for m in MODULES) + ("ThirdParty/Lua/",))
                    or path.suffix.lower() not in {".cpp", ".cs", ".h", ".hpp", ".c", ".inl", ".inc", ".txt"}):
                raise ValueError("Unexpected Lua source path " + item.filename)
        files = {name: archive.read(name) for name in names}
    meta = json.loads(files["Sources.json"])
    if (meta["SchemaVersion"] != 1 or meta["Plugin"] != PLUGIN or meta["LicenseId"] != "MIT"
            or meta["Modules"] != list(MODULES)):
        raise ValueError("Unexpected Lua source identity")
    expected = {entry["Path"] for entry in meta["Files"]}
    if len(expected) != len(meta["Files"]) or expected != set(files) - {"Sources.json"}:
        raise ValueError("Lua source inventory differs from the ZIP")
    for entry in meta["Files"]:
        match(files[entry["Path"]], entry)
    required = {PLUGIN + ".uplugin", "SOURCE-DISTRIBUTION.txt", "ThirdParty/Lua/lvm.c", *NOTICES}
    for module in MODULES:
        required.add(f"Source/{module}/{module}.Build.cs")
        if not any(n.startswith(f"Source/{module}/") and n.endswith(".cpp") for n in files):
            raise ValueError("Missing implementation of " + module)
    if not required.issubset(files) or any(not files[n].strip() for n in required):
        raise ValueError("Missing Lua source, build rules or license notice")
    return files


def verify(root):
    manifest = json.loads((root / "Config/ModKitReleaseManifest.json").read_bytes())
    inventory = {item["Path"]: item for item in manifest["Files"]}
    bundle = (root / ARCHIVE).read_bytes()
    match(bundle, inventory[ARCHIVE])
    files = source_files(bundle)
    for notice in NOTICES:
        path = INSTALLED + "/" + notice
        match(files[notice], inventory[path])
        if (root / path).read_bytes() != files[notice]:
            raise ValueError("Installed notice differs from source bundle " + notice)
    folder = root / MIRROR
    actual = {file.relative_to(folder).as_posix() for file in folder.rglob("*") if file.is_file()}
    if actual != set(files):
        raise ValueError("Source tree has missing or extra files " + str(sorted(actual ^ set(files))))
    for name, data in files.items():
        if (folder / name).read_bytes() != data:
            raise ValueError("Source tree differs from ZIP at " + name)
    return {"version": manifest["ReleaseVersion"], "files": len(files), "sha256": inventory[ARCHIVE]["Sha256"]}


if __name__ == "__main__":
    print("Verified AtlasLuaFramework", verify(Path(__file__).resolve().parents[1]))
