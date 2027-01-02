# Copyright (c) 2026-2027 Callback LLP
# SPDX-License-Identifier: MIT
"""Check a saved content mod without loading Unreal, executing a mod or contacting a store."""
import argparse
import json
from pathlib import Path, PureWindowsPath
import re


COOK_FOLDERS = {"Win64": "Windows", "Linux": "Linux", "PS4": "PS4", "PS5": "PS5",
                "XB1": "XB1", "XSX": "XSX", "Switch": "Switch", "Switch2": "Switch2"}
CONSOLE_PLATFORMS = frozenset(COOK_FOLDERS) - {"Win64", "Linux"}

MEDIA_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif"}


def source_file(name, plugin):
    parts = name.split("/")
    if any(not p or p in (".", "..") or p.endswith((" ", ".")) or PureWindowsPath(p).is_reserved()
           or re.search(r'[<>:"\\|?*\x00-\x1f]', p) for p in parts):
        return False
    suffix = Path(parts[-1]).suffix.lower()
    return (name in (plugin + ".uplugin", "ams_manifest.json", "Config/AtlasSaveSchemas.json", "Media/README.txt")
            or (len(parts) == 3 and parts[:2] == ["Config", "Tags"] and suffix == ".ini")
            or (len(parts) > 1 and parts[0] == "Content" and suffix in {".uasset", ".umap", ".ubulk", ".uexp", ".uptnl"})
            or (len(parts) > 1 and parts[0] == "Media" and suffix in MEDIA_SUFFIXES))


def validate_identity(plugin, descriptor, manifest):
    if (not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", plugin) or not descriptor.get("ExplicitlyLoaded")
            or not descriptor.get("CanContainContent") or descriptor.get("Modules")
            or descriptor.get("PreBuildSteps") or descriptor.get("PostBuildSteps")):
        raise ValueError("A source build requires a content-only, explicitly loaded Game Feature with no build scripts.")
    package = manifest["package"]
    if (package["pluginName"] != plugin or package["contentClass"] != "CreatorContent"
            or package["runtimeFormat"] != "GameFeaturePlugin" or not manifest["contentId"] or not manifest["release"]["version"]):
        raise ValueError("The creator manifest must identify this Game Feature, content ID and version.")


def dependency_specs(package):
    """Match the runtime's content ID and optional exact release version."""
    result = {}
    dependencies = package.get("dependencies", [])
    if not isinstance(dependencies, list):
        raise ValueError("Content dependencies must be a list of IDs or ID@version strings.")
    for value in dependencies:
        if not isinstance(value, str):
            raise ValueError(f"Invalid content dependency: {value!r}. Expected an ID or ID@version.")
        parts = value.strip().rsplit("@", 1)
        identity = parts[0].strip().casefold()
        version = parts[1].strip() if len(parts) == 2 else ""
        if not identity or (len(parts) == 2 and not version):
            raise ValueError("Invalid content dependency: " + value)
        if version and result.get(identity) and result[identity] != version:
            raise ValueError(f"Conflicting versions of {identity}: {result[identity]} and {version}.")
        result[identity] = version or result.get(identity, "")
    return result


def target_artifact(manifest, platform):
    artifacts = manifest["package"]["artifacts"]
    if platform in artifacts:
        return dict(artifacts[platform])
    if platform == "Linux" or platform in CONSOLE_PLATFORMS:
        return {"format": "GameFeaturePlugin", "provider": "Filesystem", "providerId": "", "providerReferences": []}
    raise ValueError(f"No artifact declared for {platform}.")


def _public(detail):
    """Keep local paths and URL parameters out of text copied to support."""
    if isinstance(detail, KeyError):
        detail = f"Missing required field {detail}."
    text = re.sub(r"(?i)https?://\S+", "[link]", str(detail))
    text = re.sub(r"(?i)([\\/](?:users|home)[\\/])[^\\/:?\r\n\x22<>|]+", r"\1[user]", text)
    text = re.sub(r"(?i)(?:[a-z]:[\\/]|\\\\|/(?:users|home|tmp|private)/)(?:[^\\/:?\r\n\x22<>|]*[\\/])*", "[...]/", text)
    return " ".join(text.split())[:600]


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def read_source(plugin, platform):
    folder = plugin if plugin.is_dir() else plugin.parent
    manifest_path = folder / "ams_manifest.json"
    if manifest_path.is_symlink():
        raise ValueError("The manifest must be a local file.")
    manifest = read(manifest_path)
    name = manifest["package"]["pluginName"]
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", name):
        raise ValueError("Invalid pluginName in ams_manifest.json.")
    descriptor = folder / (name + ".uplugin")
    if plugin not in (folder, descriptor):
        raise ValueError(f"Manifest expects {descriptor.name}, selected {plugin.name}.")
    if descriptor.is_symlink():
        raise ValueError("The manifest and descriptor must be local files.")
    validate_identity(name, read(descriptor), manifest)
    if not re.fullmatch(r"[a-zA-Z0-9_.-]+", manifest["contentId"]):
        raise ValueError("Invalid contentId in ams_manifest.json.")
    target_artifact(manifest, platform)
    return descriptor, manifest


def check_files(descriptor):
    if not any(p.is_file() for p in (descriptor.parent / "Content").rglob("*.uasset")):
        raise ValueError("No saved Game Feature asset under Content.")
    config = descriptor.parent / "Config"
    for path in config.rglob("*"):
        relative = path.relative_to(descriptor.parent).as_posix()
        if path.is_file() and not source_file(relative, descriptor.stem):
            raise ValueError(f"Unsupported mod configuration: {relative}.")


def validate(plugin, platform="Win64"):
    """Check only the local source and dependency declarations. SDK checks run separately."""
    stage = "Manifest"
    try:
        descriptor, manifest = read_source(Path(plugin), platform)
        stage = "Files"
        check_files(descriptor)
        stage = "Dependencies"
        specs = dependency_specs(manifest["package"])
        return dict(status="ok", content_id=manifest["contentId"], version=manifest["release"]["version"],
                    platform=platform, dependencies=specs, scope="source")
    except (OSError, KeyError, TypeError, ValueError, AttributeError) as error:
        return dict(status="fail", stage=stage, message=_public(error), scope="source")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plugin", type=Path, help="Mod folder or .uplugin")
    parser.add_argument("--platform", choices=tuple(COOK_FOLDERS), default="Win64")
    args = parser.parse_args()
    result = validate(args.plugin, args.platform)
    print(json.dumps(result, sort_keys=True))
    return int(result["status"] != "ok")


if __name__ == "__main__":
    raise SystemExit(main())
