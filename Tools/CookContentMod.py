# Copyright Callback LLP. All Rights Reserved.
"""Cook one content-only Game Feature against a named KLETKA base release.

Uses Unreal's DLC cooker and IoStore writer. A successful cook alone is not
runtime certification; retain the receipt and test the result in its base game.
"""
import argparse
import hashlib
import json
import os
import tempfile
import re
from pathlib import Path
import shutil
import subprocess


COOK_FOLDERS = {"Win64": "Windows", "Linux": "Linux", "PS4": "PS4", "PS5": "PS5",
                "XB1": "XB1", "XSX": "XSX", "Switch": "Switch", "Switch2": "Switch2"}
CONSOLE_PLATFORMS = frozenset(COOK_FOLDERS) - {"Win64", "Linux"}
UAT_TARGET_ALIASES = {"XboxOneGDK": "XB1", "Scarlett": "XSX"}


def verify_studio_base(release_root, release, platform, expected_sha):
    """Bind the physical target to a base captured from a studio game stage."""
    root = Path(release_root).resolve(strict=True)
    if not release or Path(release).name != release or release in (".", ".."):
        raise ValueError("Invalid studio cooking release name.")
    folder = (root / release).resolve(strict=True)
    if folder.parent != root:
        raise ValueError("The cooking release must be a child of the studio release root.")
    path = folder / "cooking-base.json"
    if not expected_sha or sha(path) != expected_sha.lower():
        raise ValueError("Console cooking requires the SHA-256 of the studio's trusted cooking-base.json.")
    data = read(path)
    uat = data.get("UatPlatform")
    cooked = data.get("CookFolder")
    if (data.get("SchemaVersion") != 1 or data.get("Platform") != platform or data.get("Release") != release
            or UAT_TARGET_ALIASES.get(uat, uat) != platform or cooked not in {uat, COOK_FOLDERS[platform]}):
        raise ValueError("Studio base does not match the selected release and physical target.")
    required = {f"{cooked}/{name}" for name in ("AssetRegistry.bin", "Metadata/DevelopmentAssetRegistry.bin",
                                                 "ModCompatibility.json", "NativeContracts.json")}
    files = {f["Path"]: f["Sha256"] for f in data["Files"]}
    if not required <= files.keys():
        raise ValueError("Incomplete studio base: " + ", ".join(sorted(required - files.keys())))
    for relative in required:
        target = (folder / relative).resolve(strict=True)
        if not target.is_relative_to(folder) or sha(target) != files[relative]:
            raise ValueError("The studio release file has changed: " + relative)
    catalog = read(folder / cooked / "ModCompatibility.json")
    companion = read(folder / cooked / "NativeContracts.json")
    if (catalog.get("Platform") != platform or catalog.get("BaseRegistrySha256") != files[cooked + "/AssetRegistry.bin"]
            or companion.get("CatalogSha256") != files[cooked + "/ModCompatibility.json"] or not companion.get("NativeContracts")):
        raise ValueError("Studio game catalog and native contracts do not match the target release.")
    return data


def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def read(path):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"{path}: {exc}") from exc


def missing_public_plugin_dependencies(descriptor, sdk, public_manifest, messages, *, for_repair=False):
    """Map rejected public packages to the undeclared plugins that own them in this SDK."""
    rejected = set()
    for message in messages:
        if "(AssetValidator_AssetReferenceRestrictions)" in message:
            # Unreal includes the referring object first, then the referenced object.
            paths = re.findall(r"'(/[^'.]+)\.[^'/]+'", message)
            rejected.update(paths[1:])
    missing = {}
    if rejected and public_manifest.is_file():
        owners = {path.parent.as_posix(): path.stem for entry in sdk["Files"]
                  if (path := Path(entry["Path"])).suffix == ".uplugin"}
        declared = {p["Name"].casefold() for p in descriptor.get("Plugins", []) if p.get("Enabled")}
        for asset in read(public_manifest)["Assets"]:
            directory, _, relative = asset["Destination"].rpartition("/Content/")
            owner = owners.get(directory)
            if owner and Path(relative).suffix in (".uasset", ".umap"):
                package = "/" + owner + "/" + Path(relative).with_suffix("").as_posix()
                if package in rejected and owner.casefold() not in declared:
                    missing.setdefault(owner, []).append(package)
    if for_repair:
        # A plugin dependency grants a whole reference domain. Do not repair a mixed
        # rejection automatically if doing so would also clear a private reference.
        for owner, packages in list(missing.items()):
            if any(path.startswith("/" + owner + "/") for path in rejected.difference(packages)):
                del missing[owner]
    return missing


def describe_preflight_failure(plugin, descriptor, sdk, public_manifest, messages):
    """Keep Unreal's diagnostics and add one descriptor fix per rejected public asset owner."""
    hints = []
    for owner in sorted(missing_public_plugin_dependencies(descriptor, sdk, public_manifest, messages)):
        entry = json.dumps({"Name": owner, "Enabled": True})
        hints.append(f"In {plugin.name}, add or enable {entry} in the existing Plugins array. "
                     "Restart the ModKit editor and validate again.")
    return " ".join(hints + ["; ".join(messages) or "See tag-preflight.log"])


def matches_authoring_project(descriptor, policy):
    """Allow enabling the delivered optional adapters and their declared external plugins."""
    if not policy or not isinstance(descriptor, dict):
        return False
    defaults = policy["Default"]
    if {k: v for k, v in descriptor.items() if k != "Plugins"} != {k: v for k, v in defaults.items() if k != "Plugins"}:
        return False
    optional = set(policy["OptionalPlugins"])
    expected = {p["Name"]: p for p in defaults["Plugins"]}
    seen = set()
    entries = descriptor.get("Plugins")
    if not isinstance(entries, list):
        return False
    for entry in entries:
        if not isinstance(entry, dict):
            return False
        name = entry.get("Name")
        if not isinstance(name, str) or name in seen:
            return False
        seen.add(name)
        if name not in optional:
            if entry != expected.get(name):
                return False
            continue
        if type(entry.get("Enabled")) is not bool or set(entry) - {"Name", "Enabled", "MarketplaceURL"}:
            return False
        if "MarketplaceURL" in entry and not isinstance(entry["MarketplaceURL"], str):
            return False
    return [entry["Name"] for entry in entries if entry["Name"] in expected] == list(expected)


def add_cooking_base(root, inventory, release, platform_folder):
    """Include optional downloaded files in the exact same verification as shipped files."""
    catalog_name = "Config/ModKitCookingBases.json"
    if catalog_name not in inventory or platform_folder not in ("Windows", "Linux"):
        return
    path = (root / catalog_name).resolve(strict=True)
    if not path.is_relative_to(root) or sha(path) != inventory[catalog_name]:
        raise ValueError("SDK delivery changed: " + catalog_name)
    catalog = read(path)
    matches = [base for base in catalog["Bases"] if base["Release"] == release
               and COOK_FOLDERS.get(base["Platform"]) == platform_folder]
    if catalog.get("SchemaVersion") != 1 or len(matches) != 1:
        raise ValueError("Unknown cooking base for this SDK and platform. Run Update-ModKit.ps1 -ListCookingBases.")
    prefix = "Releases/" + release + "/"
    for row in matches[0]["Files"]:
        name = row["Path"]
        if not name.startswith(prefix) or inventory.setdefault(name, row["Sha256"]) != row["Sha256"]:
            raise ValueError("Conflicting SDK cooking base inventory: " + name)
        if not (root / name).is_file():
            raise ValueError("Missing cooking base file. Run Update-ModKit.ps1 -CookingBase " + release)
    for name in ("ModCompatibility.json", "NativeContracts.json"):
        relative = prefix + platform_folder + "/" + name
        if (root / relative).exists() and relative not in inventory:
            raise ValueError("Unexpected cooking base companion: " + relative)


def verify_sdk_inputs(project, sdk, release, platform_folder, packages, declared_plugins):
    """Verify the released files used to author this plugin. Product-wide drift is checked at release."""
    root = project.parent
    inventory = {entry["Path"]: entry["Sha256"] for entry in sdk["Files"]}
    add_cooking_base(root, inventory, release, platform_folder)
    mounts = {"Game": "Content"}
    descriptors = {}
    for relative in inventory:
        path = Path(relative)
        if path.suffix == ".uplugin":
            descriptors[path.stem] = path.parent.as_posix()
            mounts[path.stem] = (path.parent / "Content").as_posix()

    used_files = {project.name, "Tools/CookContentMod.py"}
    plugins = {"AtlasModdingSystem", *declared_plugins}
    modules = {"AtlasModdingSystemRuntime", "AtlasModdingSystemEditor"}
    for package in packages:
        mount, _, asset = package.lstrip("/").partition("/")
        if mount == "Script":
            modules.add(asset)
        elif asset and mount in mounts:
            plugins.add(mount)
            used_files.update(mounts[mount] + "/" + asset + ext for ext in (".uasset", ".umap", ".ubulk", ".uexp"))
    for relative in inventory:
        path = Path(relative)
        if path.suffix.lower() == ".dll" and path.stem.removeprefix("UnrealEditor-") in modules:
            used_files.add(relative)
            plugins.update(name for name, directory in descriptors.items() if relative.startswith(directory + "/"))
    # Check config and descriptors for plugins on the declared dependency chain.
    pending = list(plugins.intersection(descriptors))
    visited = set()
    while pending:
        name = pending.pop()
        if name in visited:
            continue
        visited.add(name)
        directory = descriptors[name]
        relative = directory + "/" + name + ".uplugin"
        used_files.add(relative)
        source = (root / relative).resolve()
        if not source.is_relative_to(root) or not source.is_file() or sha(source) != inventory[relative]:
            raise ValueError("SDK delivery changed: " + relative)
        pending.extend(p["Name"] for p in read(source).get("Plugins", []) if p.get("Enabled") and p["Name"] in descriptors)
        used_files.update(p for p in inventory if p.startswith(directory + "/Config/"))
    prefix = "Releases/" + release + "/"
    used_files.update(p for p in inventory if (p.startswith("Config/") and p != "Config/ModKitPublishing.json") or p.startswith(prefix + platform_folder + "/")
                      or p == prefix + "cooking-base.json")
    verified = []
    for relative in sorted(used_files.intersection(inventory)):
        path = (root / relative).resolve()
        if not path.is_relative_to(root):
            raise ValueError("SDK inventory escapes its project: " + relative)
        if not path.is_file() or sha(path) != inventory[relative]:
            if path != project or not path.is_file() or not matches_authoring_project(read(path), sdk.get("ProjectDescriptorPolicy")):
                raise ValueError("SDK delivery changed: " + relative)
        verified.append(relative)
    return verified


def record_dependencies(base, platform, direct, cooked_imports, author_native, receipt, contracts=None):
    catalog_path = base.parent / "ModCompatibility.json"
    if not catalog_path.is_file():
        return "This cooking base predates dependency catalogs; the original exact-base receipt was retained."
    catalog = read(catalog_path)
    if (catalog.get("SchemaVersion") != 1 or catalog["Platform"] != platform
            or catalog["BaseRegistrySha256"] != receipt["BaseRegistrySha256"] or not catalog["CookFormat"]):
        raise ValueError("Mod compatibility catalog does not match the selected platform and base registry.")
    released_contracts = {}
    companion_path = base.parent / "NativeContracts.json"
    if contracts and companion_path.is_file():
        companion = read(companion_path)
        if (companion.get("SchemaVersion") != 1 or companion.get("CatalogSha256") != sha(catalog_path)
                or not isinstance(companion.get("NativeContracts"), dict)):
            raise ValueError("The native contract catalog does not match this cooking base.")
        released_contracts = companion["NativeContracts"]
    verified_contracts = {}
    required = {}
    native = {}
    missing = set()
    # Released development registries carry editor-only imported-class metadata
    # even for runtime assets. Actual cooked imports are checked separately.
    editor_classes = {"/Script/UnrealEd", "/Script/UMGEditor"}
    invalid_imports = editor_classes.intersection(cooked_imports)
    if invalid_imports:
        raise ValueError("Cooked mod packages import editor-only classes: " + ", ".join(sorted(invalid_imports)))
    pending = (set(direct) - editor_classes) | {"/Script/CoreUObject", "/Script/Engine", "/Script/GameFeatures"}
    while pending:
        name = pending.pop()
        if name in required or name in missing:
            continue
        if name.startswith("/Script/"):
            observed = author_native.get(name)
            used = (contracts or {}).get(name)
            released = released_contracts.get(name)
            if not isinstance(observed, str) or not re.fullmatch("[0-9A-Fa-f]{40}", observed):
                raise ValueError("Missing authoring module fingerprint: " + name)
            if used and released and name in cooked_imports:
                for path, fingerprint in used.items():
                    if (not path.startswith(name + ".") or not re.fullmatch("[0-9a-f]{64}", fingerprint)
                            or released.get(path) != fingerprint):
                        raise ValueError("The mod uses a native type or function incompatible with this cooking base: " + path)
                verified_contracts[name] = dict(sorted(used.items()))
            elif observed != catalog["NativePackages"].get(name):
                raise ValueError("The ModKit native layout does not match this cooking base: " + name
                                 + ". Use the SDK released with the base. The mod was not packaged for delivery.")
            native[name] = observed
        value = catalog["Packages"].get(name)
        if not value:
            missing.add(name)
            continue
        if not re.fullmatch("[0-9a-fA-F]{64}", value):
            raise ValueError("Invalid released package fingerprint for " + name)
        required[name] = value
        pending.update(edge for edge in catalog["Dependencies"].get(name, []) if edge != "/Script/UnrealEd")
    receipt.update(SchemaVersion=3, CookFormat=catalog["CookFormat"], NativeImports=dict(sorted(native.items())))
    if missing:
        receipt["ExactCatalogSha256"] = sha(catalog_path)
        return "Exact-base only; no released fingerprint for " + ", ".join(sorted(missing))
    receipt["RequiredPackages"] = dict(sorted(required.items()))
    if verified_contracts:
        receipt["NativeContracts"] = dict(sorted(verified_contracts.items()))
    return "Recorded %d released game and native dependencies." % len(required)


def provider_index(project, platform, plugin_name):
    return project.parent / "Saved/AtlasAuthoring/CookedDependencies" / platform / (plugin_name + ".json")


def source_asset_fingerprints(content):
    return {p.relative_to(content).as_posix(): sha(p) for p in content.rglob("*")
            if p.suffix.lower() in (".umap", ".uasset") and p.is_file()}


def save_provider_index(project, plugin, platform, package, cooked_assets, content_prefix, source_hashes, manifest_hash):
    # This local index is only an authoring aid. The installed package keeps its usual AMS receipt.
    content = plugin.parent / "Content"
    files = {}
    for cooked_path in cooked_assets:
        relative = cooked_path[len(content_prefix):]
        if relative not in source_hashes or sha(content / relative) != source_hashes[relative]:
            raise ValueError(f"{relative} changed during cook. Save your changes and cook again.")
        files[relative] = source_hashes[relative]
    index = provider_index(project, platform, plugin.stem)
    index.parent.mkdir(parents=True, exist_ok=True)
    data = {"Package": str(package), "ReceiptSha256": sha(package / "ams_cooked.json"),
            "SourceManifestSha256": manifest_hash, "PackageManifestSha256": sha(package / "ams_manifest.json"), "Assets": files}
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=index.parent, delete=False) as tmp:
        json.dump(data, tmp, sort_keys=True)
    os.replace(tmp.name, index)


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


def checked_provider(project, provider, mount, platform, base_hash, version):
    external = {}
    source_manifest = provider / "ams_manifest.json"
    identity = read(source_manifest)["contentId"]
    help_text = f"Cook {mount} ({identity}) for this platform and cooking base first."
    index = provider_index(project, platform, mount)
    if not index.is_file():
        raise ValueError(help_text)
    info = read(index)
    package = Path(info["Package"]).resolve()
    receipt_path = package / "ams_cooked.json"
    if (not receipt_path.is_file() or sha(receipt_path) != info["ReceiptSha256"]
            or sha(source_manifest) != info["SourceManifestSha256"]):
        raise ValueError(help_text)
    receipt = read(receipt_path)
    published_path = package / "ams_manifest.json"
    if info.get("PackageManifestSha256") and sha(published_path) != info["PackageManifestSha256"]:
        raise ValueError(help_text)
    published = read(published_path)
    actual = published["release"]["version"]
    if (published["contentId"].casefold() != identity.casefold()
            or published["package"]["pluginName"] != mount
            or published["package"]["artifacts"].get(platform, {}).get("hashSha256") != sha(receipt_path)
            or read(source_manifest)["release"]["version"] != actual):
        raise ValueError(help_text)
    if version and actual != version:
        raise ValueError(f"{identity} requires version {version}; the cooked version is {actual}.")
    if (receipt["ContentId"].casefold() != identity.casefold() or receipt["PluginName"] != mount or receipt["Platform"] != platform
            or receipt["BaseRegistrySha256"] != base_hash):
        raise ValueError(help_text)
    for payload in receipt["Files"]:
        path = (package / payload["Path"]).resolve()
        if not path.is_relative_to(package) or not path.is_file() or sha(path) != payload["Sha256"]:
            raise ValueError(help_text)
    if sha(provider / (mount + ".uplugin")) != sha(package / (mount + ".uplugin")):
        raise ValueError(help_text)
    content = (provider / "Content").resolve()
    for relative, fingerprint in info["Assets"].items():
        source = (content / relative).resolve()
        if (not source.is_relative_to(content) or source.suffix not in (".umap", ".uasset")
                or not source.is_file() or sha(source) != fingerprint):
            raise ValueError(help_text)
        name = "/" + mount + "/" + source.relative_to(content).with_suffix("").as_posix()
        external[name] = source
    return package, external


def find_cooked_providers(project, plugin, manifest, declared_plugins, platform, base_hash, packages):
    external = {}
    root = project.parent / "Plugins/GameFeatures"
    required_ids = dependency_specs(manifest["package"])
    for mount in sorted({p.split("/")[1] for p in packages if p.startswith("/") and p.count("/") >= 2}):
        if mount == plugin.stem:
            continue
        provider = root / mount
        source_manifest = provider / "ams_manifest.json"
        if not source_manifest.is_file():
            continue
        identity = read(source_manifest)["contentId"]
        if mount not in declared_plugins or identity.casefold() not in required_ids:
            raise ValueError(f"Assets from {mount} require an enabled {mount}.uplugin dependency and AMS content dependency {identity}.")
        _, exported = checked_provider(project, provider, mount, platform, base_hash, required_ids[identity.casefold()])
        external.update(exported)
        missing = {p for p in packages if p.startswith("/" + mount + "/")} - external.keys()
        if missing:
            raise ValueError(f"{mount} did not export {', '.join(sorted(missing))}. Cook the provider with those assets first.")
    return external


def target_artifact(manifest, platform):
    artifacts = manifest["package"]["artifacts"]
    if platform in artifacts:
        return dict(artifacts[platform])
    if platform == "Linux" or platform in CONSOLE_PLATFORMS:
        return {"format": "GameFeaturePlugin", "provider": "Filesystem", "providerId": "", "providerReferences": []}
    raise ValueError(f"No artifact declared for {platform}.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sdk-project", type=Path, required=True)
    parser.add_argument("--plugin", type=Path, required=True)
    parser.add_argument("--engine-root", type=Path, required=True)
    parser.add_argument("--base-release-root", type=Path, required=True)
    parser.add_argument("--base-release", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--platform", choices=tuple(COOK_FOLDERS), default="Win64")
    parser.add_argument("--studio-base-sha256", help="For console targets, pin the cooking-base.json from the receiving studio game build.")
    args = parser.parse_args()
    project = args.sdk_project.resolve(strict=True)
    plugin = args.plugin.resolve(strict=True)
    engine = args.engine_root.resolve(strict=True)
    releases = args.base_release_root.resolve(strict=True)
    output = args.output.resolve()
    assert not output.exists(), "Choose a new output directory; previous evidence is retained"
    assert plugin.is_relative_to(project.parent / "Plugins/GameFeatures"), "Plugin must belong to this SDK"
    descriptor = read(plugin)
    assert not descriptor.get("Modules"), "This route delivers cooked content, not native game DLLs"
    assert descriptor.get("ExplicitlyLoaded") and descriptor.get("CanContainContent"), "Expected a content Game Feature"
    release = project.parent / "Config/ModKitReleaseManifest.json"
    sdk = read(release)
    if args.platform not in CONSOLE_PLATFORMS and releases != project.parent / "Releases":
        raise ValueError("Select the Releases directory in the same ModKit as the SDK project.")
    target_folder = COOK_FOLDERS[args.platform]
    studio = verify_studio_base(releases, args.base_release, args.platform, args.studio_base_sha256) if args.platform in CONSOLE_PLATFORMS else None
    cook_platform = studio["CookFolder"] if studio else target_folder
    uat_platform = studio["UatPlatform"] if studio else args.platform
    declared_plugins = {p["Name"] for p in descriptor.get("Plugins", []) if p.get("Enabled")}
    verify_sdk_inputs(project, sdk, args.base_release, cook_platform, set(), declared_plugins)
    base = (releases / args.base_release / cook_platform / "AssetRegistry.bin").resolve(strict=True)
    assert base.is_relative_to(releases), "Base release name escapes its root"
    assert (base.parent / "Metadata/DevelopmentAssetRegistry.bin").is_file(), "IoStore requires the base development registry"
    source_manifest = plugin.parent / "ams_manifest.json"
    manifest_hash = sha(source_manifest)
    descriptor_hash = sha(plugin)
    manifest = read(source_manifest)
    assert manifest["package"]["pluginName"] == plugin.stem, "Manifest and descriptor names differ"
    artifact = target_artifact(manifest, args.platform)
    # Only narrowly validated tag configuration belongs to an external cooked mod.
    tag_files = sorted((plugin.parent / "Config/Tags").glob("*.ini"))
    config_files = [p for p in (plugin.parent / "Config").rglob("*") if p.is_file()]
    output.mkdir(parents=True)
    report = {"SchemaVersion": 1, "Success": False, "Stage": "ValidateManifestAndAssets", "PluginName": plugin.stem,
              "SdkReleaseManifestSha256": sha(release), "BaseRelease": args.base_release, "Platform": args.platform,
              "BaseRegistrySha256": sha(base), "SdkProject": str(project), "Output": str(output)}
    try:
        unsupported = set(config_files).difference(tag_files, [plugin.parent / "Config/AtlasSaveSchemas.json"])
        if unsupported:
            raise ValueError("Unsupported mod configuration: " + ", ".join(sorted(str(p.relative_to(plugin.parent)) for p in unsupported)))
        # The editor and runtime share the same native validator; do not maintain a
        # second parser in this cooker. Its output is required before starting UAT.
        preflight = output / "tag-preflight.json"
        script = output / "tag-preflight.py"
        script.write_text("import json, unreal\nfrom pathlib import Path\n"
            + "result = unreal.AMSManifestValidationBlueprintLibrary.validate_manifest_file(" + repr(str(source_manifest)) + ")\n"
            + "valid = result is not None and result.valid\n"
            + "messages = [str(m.message) for m in result.messages] if result else ['Native manifest validation failed.']\n"
            + "scanned_contract = unreal.AMSManifestValidationBlueprintLibrary.compute_plugin_network_contract(" + repr(plugin.stem) + ") if valid else ''\n"
            + "registry = unreal.AssetRegistryHelpers.get_asset_registry()\nregistry.search_all_assets(True)\n"
            + "validator = unreal.get_editor_subsystem(unreal.EditorValidatorSubsystem)\n"
            + "direct = set()\n"
            + "options = unreal.AssetRegistryDependencyOptions(include_soft_package_references=True, include_hard_package_references=True, include_game_package_references=True, include_editor_only_package_references=False, include_searchable_names=False, include_soft_management_references=False, include_hard_management_references=False)\n"
            + "assets = registry.get_assets_by_path(" + repr('/'+plugin.stem) + ", recursive=True) if scanned_contract else []\n"
            + "if not assets:\n    messages.append('No mod assets could be scanned. Confirm that the feature contains a saved Game Feature Data asset.')\n    valid = False\n"
            + "for asset in assets:\n"
            + "    direct.add(str(asset.asset_class_path.package_name))\n"
            + "    direct.update(str(p) for p in registry.get_dependencies(asset.package_name, options) or [])\n"
            + "    state, errors, warnings = validator.is_asset_valid(asset, unreal.DataValidationUsecase.MANUAL)\n"
            + "    messages.extend(str(asset.package_name) + ': ' + str(e) for e in errors)\n"
            + "    valid = valid and state != unreal.DataValidationResult.INVALID and not errors\n"
            + "report = {'Success': bool(valid), 'Messages': messages, 'AssetCount': len(assets), 'Dependencies': sorted(p for p in direct if not p.startswith(" + repr('/'+plugin.stem+'/') + "))}\n"
            + "report['NetworkContract'] = scanned_contract\n"
            + "Path(" + repr(str(preflight)) + ").write_text(json.dumps(report, indent=2), encoding='utf-8')\n"
            + "assert valid, 'Mod preflight failed: ' + str(report)\n", encoding="utf-8")
        # Unreal reparses the quoted -script value and interprets Windows sequences such as \t as escapes.
        command = [str(engine / "Engine/Binaries/Win64/UnrealEditor-Cmd.exe"), str(project),
                   "-run=pythonscript", "-script=" + script.as_posix(), "-unattended", "-nullrhi", "-RenderOffScreen",
                   "-UserDir=" + str(output / "EditorUser"), "-nosound", "-nop4"]
        with (output / "tag-preflight.log").open("w", encoding="utf-8") as log:
            code = subprocess.call(command, stdout=log, stderr=subprocess.STDOUT)
        report["TagPreflight"] = read(preflight) if preflight.is_file() else {"Success": False}
        if code != 0 or not report["TagPreflight"]["Success"]:
            reasons = report["TagPreflight"].get("Messages", [])
            detail = describe_preflight_failure(plugin, descriptor, sdk, project.parent / "Config/ModKitPublicAssets.json", reasons)
            raise ValueError("Manifest/asset preflight failed. " + detail)
        report["Stage"] = "CookAndStage"
        source_hashes = source_asset_fingerprints(plugin.parent / "Content")
        tag_hashes = {str(path): sha(path) for path in tag_files}
        cmd = [str(engine / "Engine/Build/BatchFiles/RunUAT.bat"), "BuildCookRun", "-WaitForUATMutex",
               "-project=" + str(project), "-platform=" + uat_platform,
               "-clientconfig=Development", "-cook", "-stage", "-pak", "-iostore",
               "-unrealexe=" + str(engine / "Engine/Binaries/Win64/UnrealEditor-Cmd.exe"),
               "-skipbuildeditor", "-unattended", "-nop4", "-utf8output", "-nodebuginfo",
               "-dlcname=" + str(plugin), "-basedonreleaseversion=" + args.base_release,
               "-basedonreleaseversionroot=" + str(releases),
               "-stagingdirectory=" + str(output / "Stage"), "-cookoutputdir=" + str(output / "Cook" / cook_platform),
               # Keep tag config only in its individually hashed loose delivery.
               # UAT otherwise also stages plugin Config inside the PAK.
               '-ini:PakFileRules:[AtlasModLooseTags]:bExcludeFromPaks=true,[AtlasModLooseTags]:bOverrideChunkManifest=true,[AtlasModLooseTags]:Files=.../Config/Tags/*.ini,[AtlasModAuthoringSchema]:bExcludeFromPaks=true,[AtlasModAuthoringSchema]:bOverrideChunkManifest=true,[AtlasModAuthoringSchema]:Files=.../Config/AtlasSaveSchemas.json',
               '-AdditionalCookerOptions=-CookAgainstFixedBase -SkipZenStore -CookSkipRequests -CookDir="'
               + str(plugin.parent / "Content") + '" -NoLogTimes -nullrhi -RenderOffScreen -unattended -UserDir="'
               # UAT strips a trailing quote from this whole option value. Keep a
               # final standalone flag so the inner UserDir quote remains paired.
               + str(output / "CookerUser") + '" -NoSplash']
        providers = find_cooked_providers(project, plugin, manifest, declared_plugins, args.platform,
                                          report["BaseRegistrySha256"], report["TagPreflight"]["Dependencies"])
        provider_hashes = {name: sha(path) for name, path in providers.items()}
        if providers:
            assets_file = output / "dependency-assets.txt"
            assets_file.write_text("\n".join(sorted(path.as_posix() for path in providers.values())) + "\n", encoding="utf-8")
            cmd[-1] += ' -ExtraReleaseVersionAssets="' + assets_file.as_posix() + '" -NoSplash'
            report["CookedProviderPackages"] = sorted(providers)
        report["Command"] = cmd
        with (output / "uat.log").open("w", encoding="utf-8") as log:
            code = subprocess.call(cmd, stdout=log, stderr=subprocess.STDOUT)
        report["ExitCode"] = code
        critical = re.compile(r"Failed to find script package|Failed to load Outer|LogBlueprint.*Error:|LogCook.*Error:|No files found to cook", re.I)
        lines = (output / "uat.log").read_text(encoding="utf-8", errors="replace").splitlines()
        mod_path = "/" + plugin.stem.casefold() + "/"
        diagnostics = []
        for index, line in enumerate(lines):
            if "default material will be used in game" in line.casefold() and mod_path in line.replace("\\", "/").casefold():
                reason = [line.strip()]
                for detail in lines[index+1:index+9]:
                    if not detail.strip() or not detail[0].isspace():
                        break
                    reason.append(detail.strip())
                diagnostics.append("\n".join(reason))
            elif critical.search(line):
                diagnostics.append(line.strip())
        report["CriticalDiagnostics"] = diagnostics
        archive = re.compile(r"Save IoStoreShaderCodeArchive '" + re.escape(plugin.stem) + r"-([^-']+)-[^']+'")
        report["PackagedShaderFormats"] = sorted({match[1] for line in lines if (match := archive.search(line))})
        if report["CriticalDiagnostics"]:
            raise ValueError(report["CriticalDiagnostics"][0] + " (see uat.log)")
        assert code == 0, "Unreal DLC cook/stage failed; inspect uat.log"
        content_prefix = project.stem + "/Plugins/GameFeatures/" + plugin.parent.name + "/Content/"
        shader_formats = {}
        info_prefix = "ShaderAssetInfo-" + plugin.stem + "-"
        for info in (output / "Cook" / cook_platform / content_prefix).glob(info_prefix + "*.assetinfo.json"):
            shader_format = info.name.removeprefix(info_prefix).split("-", 1)[0]
            for entry in read(info)["ShaderCodeToAssets"]:
                for asset in entry["Assets"]:
                    if asset.startswith("/" + plugin.stem + "/"):
                        shader_formats.setdefault(asset, set()).add(shader_format)
        report["MaterialShaderFormats"] = {asset: sorted(formats) for asset, formats in sorted(shader_formats.items())}
        for asset, formats in shader_formats.items():
            missing = formats.difference(report["PackagedShaderFormats"])
            if missing:
                raise ValueError(f"{asset}: shader code was cooked for {', '.join(sorted(missing))} but its library was not staged in IoStore. See uat.log.")
        cooked_assets = [path.relative_to(output / "Cook" / cook_platform).as_posix()
                         for path in (output / "Cook" / cook_platform).rglob("*")
                         if path.suffix in (".uasset", ".umap")]
        report["CookedAssets"] = sorted(cooked_assets)
        assert cooked_assets and all(path.startswith(content_prefix) for path in cooked_assets), (
            "DLC cooked assets outside its owning plugin; refuse to ship another mod or base content")
        dependencies = set(report["TagPreflight"]["Dependencies"])
        report["Stage"] = "InspectCookedImports"
        cooked_imports = set()
        author_native = {}
        contracts = {}
        if (base.parent / "ModCompatibility.json").is_file():
            imports_path = output / "cooked-imports.json"
            inspect = [str(engine / "Engine/Binaries/Win64/UnrealEditor-Cmd.exe"), str(project), "-run=AtlasModCookContract",
                       "-CookedContent=" + str(output / "Cook" / cook_platform / content_prefix),
                       "-PluginName=" + plugin.stem, "-Output=" + str(imports_path), "-UserDir=" + str(output / "EditorUser"),
                       "-ini:Engine:[ConsoleVariables]:s.AllowUnversionedContentInEditor=1",
                       "-nullrhi", "-RenderOffScreen", "-unattended", "-nosound", "-nop4"]
            with (output / "cooked-imports.log").open("w", encoding="utf-8") as log:
                subprocess.run(inspect, stdout=log, stderr=subprocess.STDOUT, check=True)
            imports = read(imports_path)
            if imports["CookedPackages"] != len(cooked_assets):
                raise ValueError("Cooked import inspection did not cover every exported package.")
            cooked_imports.update(imports["Imports"])
            dependencies.update(cooked_imports)
            author_native = imports["NativePackages"]
            contracts = imports.get("NativeContracts", {})
        compatibility = {"BaseRegistrySha256": sha(base)}
        report["Stage"] = "CheckCookDependencies"
        used_providers = {}
        for name in sorted(dependencies.intersection(providers)):
            path = providers[name]
            if sha(path) != provider_hashes[name]:
                raise ValueError(f"Dependency asset changed during cook: {name}. Cook its provider and retry.")
            used_providers[path.relative_to(project.parent).as_posix()] = provider_hashes[name]
        report["UsedProviderAssets"] = used_providers
        report["CookCompatibility"] = record_dependencies(base, args.platform, dependencies - providers.keys(), cooked_imports,
                                                            author_native, compatibility, contracts)
        inputs = dependencies.union(compatibility.get("RequiredPackages", {}))
        report["VerifiedSdkInputs"] = verify_sdk_inputs(project, sdk, args.base_release, cook_platform, inputs, declared_plugins)
        stage = output / "Stage"
        report["Stage"] = "AssemblePackage"
        if sha(source_manifest) != manifest_hash or sha(plugin) != descriptor_hash:
            raise ValueError("The manifest or plugin descriptor changed during cook. Save your changes and cook again.")
        paks = list(stage.rglob("*.pak"))
        assert len(paks) == 1, "Expected exactly one plugin container; inspect staging before export"
        pak = paks[0]
        assert pak.with_suffix(".utoc").is_file() and pak.with_suffix(".ucas").is_file(), "IoStore container pair missing"
        # Keep an ordinary installed Game Feature descriptor. The cooked payload
        # is rebased by the AMS owner to this plugin's actual installation root.
        package = output / "Package"
        package.mkdir()
        shutil.copy2(plugin, package / plugin.name)
        if (plugin.parent / "Media").is_dir():
            shutil.copytree(plugin.parent / "Media", package / "Media")
        target_paks = package / "Content/Paks" / target_folder
        target_paks.mkdir(parents=True)
        payloads = [package / plugin.name]
        for source in sorted(pak.parent.iterdir()):
            if not re.fullmatch(re.escape(pak.stem) + r"(?:_s\d+)?\.(?:pak|utoc|ucas|sig)", source.name):
                continue
            target = target_paks / source.name
            shutil.copy2(source, target)
            payloads.append(target)
        assert all(sha(path) == tag_hashes[str(path)] for path in tag_files), "Tag files changed during cook; rerun preflight/cook"
        for source in tag_files:
            target = package / "Config/Tags" / source.name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
            payloads.append(target)
        cooked = {"SchemaVersion": 2, "ContentId": manifest["contentId"], "PluginName": plugin.stem, "Platform": args.platform,
                  "BaseRelease": args.base_release, "BaseRegistrySha256": sha(base),
                  "SdkReleaseManifestSha256": sha(release),
                  "Files": [{"Path": path.relative_to(package).as_posix(), "Sha256": sha(path)}
                            for path in sorted(payloads)]}
        receipt = package / "ams_cooked.json"
        cooked.update(compatibility)
        receipt.write_text(json.dumps(cooked, indent=2) + "\n", encoding="utf-8")
        manifest["package"]["compatibilityHash"] = report["TagPreflight"]["NetworkContract"]
        artifact["relativeInstallPath"] = plugin.name
        artifact["hashSha256"] = sha(receipt)
        # Each archive delivers only the selected platform; keep other targets in the author's source.
        manifest["package"]["artifacts"] = {args.platform: artifact}
        manifest["package"].pop("releaseArtifactHashes", None)
        (package / "ams_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        save_provider_index(project, plugin, args.platform, package, cooked_assets, content_prefix, source_hashes, manifest_hash)
        report.update(Success=True, Stage="PackageCreated", Package=str(package), CookedReceiptSha256=sha(receipt), Files=cooked["Files"])
    except Exception as exc:
        report["Failure"] = str(exc)
        raise
    finally:
        (output / "result.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(output / "result.json", flush=True)


if __name__ == "__main__":
    main()
