# Copyright Callback LLP. All Rights Reserved.
"""Prepare store uploads from a verified cooked Game Feature. Never sends credentials or uploads."""
import argparse
import hashlib
import html
import importlib.util
import json
from pathlib import Path, PurePosixPath
import re
import runpy
import shutil
import uuid
import zipfile
import warnings

_metadata_spec = importlib.util.spec_from_file_location('steam_workshop_metadata', Path(__file__).with_name('SteamWorkshopMetadata.py'))
_metadata = importlib.util.module_from_spec(_metadata_spec); _metadata_spec.loader.exec_module(_metadata)
bind_manifest = _metadata.bind_manifest
MEDIA_SUFFIXES = runpy.run_path(str(Path(__file__).with_name("ExportContentModSource.py")))["MEDIA_SUFFIXES"]

STORE_PLATFORMS = {"Win64": "windows", "Linux": "linux", "PS4": "ps4", "PS5": "ps5", "XB1": "xboxone",
                   "XSX": "xboxseriesx", "Switch": "switch", "Switch2": "switch2"}
STORE_ALIASES = {"ModIo": {"mod.io", "modio", "mod_io", "mod-io"}, "SteamWorkshop": {"steamworkshop", "steam", "workshop"}}
STORE_LABELS = {"SteamWorkshop": "Steam Workshop", "ModIo": "mod.io"}
VERIFIED_UPLOADS = {"SteamWorkshop": {"upload-metadata-verified"}, "ModIo": {"file-verified", "private-file-verified"}}


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def digest(path):
    value = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


write = _metadata.write_json_atomic


def history_json(path, *, required=False):
    try:
        data = read(path)
        if not isinstance(data, dict):
            raise ValueError("expected an object")
        return data
    except (OSError, ValueError) as error:
        message = f"Unreadable publication record {path}. Check the store page before retrying. {error}"
        if required:
            raise ValueError(message) from error
        warnings.warn(message, RuntimeWarning)
        return {}


def publication_records(records, content):
    for path in sorted(records.glob("*/upload-result.json")):
        meta_path = path.with_name("publish.json")
        if not meta_path.is_file():
            continue
        meta = history_json(meta_path)
        if not meta:
            if str(history_json(path).get("ContentId", "")).casefold() == content.casefold():
                raise ValueError(f"Repair the publication record for {content} in {meta_path} before retrying.")
            continue
        if str(meta.get("ContentId", "")).casefold() != content.casefold():
            continue
        result = history_json(path, required=True)
        if str(result.get("ContentId", "")).casefold() == content.casefold():
            yield path, meta, result


def contained(root, relative):
    if not isinstance(relative, str) or "\\" in relative or ":" in relative:
        raise ValueError("Expected a package-relative path: " + str(relative))
    parts = PurePosixPath(relative)
    if parts.is_absolute() or not parts.parts or ".." in parts.parts or str(parts) != relative:
        raise ValueError("Path escapes or ambiguously names a package file: " + relative)
    path = (root / relative).resolve(strict=True)
    if not path.is_relative_to(root.resolve()) or not path.is_file():
        raise ValueError("Package file escapes its root: " + relative)
    return path


def numeric_id(value, label, optional=False):
    value = str(value).strip()
    if optional and not value:
        return ""
    if not re.fullmatch(r"[1-9][0-9]{0,19}", value) or int(value) > 2**64-1:
        raise ValueError(label + " must be a positive numeric store ID.")
    return value


def load_workflow():
    spec = importlib.util.spec_from_file_location("content_mod_workflow", Path(__file__).with_name("ContentModWorkflow.py"))
    workflow = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(workflow)
    return workflow


def validate_package(root, *, studio_platform=None):
    root = Path(root).resolve(strict=True)
    if any(p.name.startswith(".ams-") and "incomplete" in p.name for p in root.rglob("*")):
        raise ValueError("The package contains an incomplete-operation marker.")
    manifest = read(root / "ams_manifest.json")
    receipt = read(root / "ams_cooked.json")
    package = manifest["package"]
    content_id, name = manifest["contentId"], package["pluginName"]
    if not re.fullmatch(r"[a-zA-Z0-9_.-]+", content_id) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", name):
        raise ValueError("Invalid canonical ContentId or plugin name.")
    platform = receipt.get("Platform")
    folders = {"Win64": "Windows", "Linux": "Linux"}
    if studio_platform:
        cooker = runpy.run_path(str(Path(__file__).with_name("CookContentMod.py")))
        if studio_platform not in cooker["CONSOLE_PLATFORMS"] or platform != studio_platform:
            raise ValueError("This studio receipt belongs to a different cook platform.")
        folders[platform] = cooker["COOK_FOLDERS"][platform]
    if package.get("contentClass") != "CreatorContent" or package["runtimeFormat"] != "GameFeaturePlugin" or receipt.get("SchemaVersion") not in (2, 3) or platform not in folders:
        raise ValueError("Publishing supports verified Windows or Linux content-only Game Features.")
    if receipt["SchemaVersion"] == 3:
        if not isinstance(receipt.get("CookFormat"), str) or not receipt["CookFormat"]:
            raise ValueError("The cooked mod has no serialization format.")
        required = receipt.get("RequiredPackages")
        if "ExactCatalogSha256" in receipt:
            exact = receipt["ExactCatalogSha256"]
            if "RequiredPackages" in receipt or not isinstance(exact, str) or not re.fullmatch("[a-fA-F0-9]{64}", exact):
                raise ValueError("The cooked mod has an invalid exact-base dependency record.")
        elif (not isinstance(required, dict) or not {"/Script/CoreUObject", "/Script/Engine", "/Script/GameFeatures"} <= required.keys()
                or any(not name.startswith("/") or not isinstance(value, str) or not re.fullmatch("[a-fA-F0-9]{64}", value)
                       for name, value in required.items())):
            raise ValueError("The cooked mod has an incomplete dependency record.")
        native = receipt.get("NativeImports")
        scripts = {"/Script/CoreUObject", "/Script/Engine", "/Script/GameFeatures"}
        if isinstance(required, dict):
            scripts.update(name for name in required if name.startswith("/Script/"))
        if (not isinstance(native, dict) or not scripts <= native.keys()
                or any(not name.startswith("/Script/") or not isinstance(value, str)
                       or not re.fullmatch("[a-fA-F0-9]{40}", value) for name, value in native.items())):
            raise ValueError("The cooked mod has incomplete authoring SDK fingerprints.")
        if "NativeContracts" in receipt:
            contracts = receipt["NativeContracts"]
            if not isinstance(contracts, dict) or not contracts or not isinstance(required, dict):
                raise ValueError("The cooked mod has invalid native import contracts.")
            for module, entries in contracts.items():
                if module not in native or module not in required or not isinstance(entries, dict) or not entries:
                    raise ValueError("Invalid native import contract for " + module)
                for path, value in entries.items():
                    if not path.startswith(module + ".") or not isinstance(value, str) or not re.fullmatch("[a-fA-F0-9]{64}", value):
                        raise ValueError("Invalid native type or function fingerprint: " + path)
    if receipt.get("ContentId") != content_id or receipt.get("PluginName") != name:
        raise ValueError("The cooked receipt belongs to another mod.")
    if not receipt.get("BaseRelease") or not re.fullmatch(r"[a-fA-F0-9]{64}", receipt.get("BaseRegistrySha256", "")):
        raise ValueError("The cooked package has no identifiable receiving game release.")
    if set(package["artifacts"]) != {platform}:
        raise ValueError("A package must not advertise unbuilt platform artifacts.")
    artifact = package["artifacts"][platform]
    if artifact["relativeInstallPath"] != name + ".uplugin" or artifact["hashSha256"] != digest(root / "ams_cooked.json"):
        raise ValueError("The manifest does not match its cooked artifact.")
    files = {"ams_manifest.json", "ams_cooked.json"}
    payloads = set()
    for entry in receipt["Files"]:
        relative = entry["Path"]
        path = contained(root, relative)
        if relative in files or relative.casefold() in {v.casefold() for v in payloads}:
            raise ValueError("Duplicate or reserved cooked receipt path: " + relative)
        allowed = relative == name + ".uplugin" or (
            relative.startswith("Content/Paks/" + folders[platform] + "/") and path.suffix.lower() in (".pak", ".utoc", ".ucas", ".sig")) or (
            relative.startswith("Config/Tags/") and len(PurePosixPath(relative).parts) == 3 and path.suffix.lower() == ".ini")
        if not allowed or digest(path) != entry["Sha256"]:
            raise ValueError("Unexpected or changed cooked payload: " + relative)
        payloads.add(relative)
    if name + ".uplugin" not in payloads or not all(any(p.endswith(ext) for p in payloads) for ext in (".pak", ".utoc", ".ucas")):
        raise ValueError("The cooked plugin descriptor or container set is incomplete.")
    descriptor = read(root / (name + ".uplugin"))
    if descriptor.get("Modules") or not descriptor.get("ExplicitlyLoaded") or not descriptor.get("CanContainContent"):
        raise ValueError("This publication route does not ship native game DLLs.")
    files.update(payloads)
    profile = manifest["profile"]
    card = profile["card"]
    if not all(isinstance(v, str) and v.strip() for v in (profile.get("displayName"), card.get("shortDescription"), manifest["release"].get("version"))):
        raise ValueError("Fill the mod title, short description and version in the Wizard, then cook again.")
    media = [card.get("iconPath", ""), card.get("bannerPath", ""), *card.get("previewImagePaths", [])]
    for relative in filter(None, media):
        path = contained(root, relative)
        if not relative.startswith("Media/") or path.suffix.lower() not in MEDIA_SUFFIXES:
            raise ValueError("Upload media must be local images under Media/: " + relative)
        files.add(relative)
    # Unknown editor files, credentials, source assets and symlinks are never silently shipped.
    for path in root.rglob("*"):
        if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
            raise ValueError("Package links are unsupported: " + str(path))
        if path.is_file() and path.relative_to(root).as_posix() not in files:
            # Cook may retain alternative local card images; these are not uploaded.
            relative = path.relative_to(root).as_posix()
            if relative in ('Media/README.txt', 'Media/README.md'):
                continue  # The Wizard's media-authoring note is not game content.
            if not relative.startswith("Media/") or path.suffix.lower() not in MEDIA_SUFFIXES:
                raise ValueError("Unexpected file in the cooked package: " + relative)
    return manifest, receipt, {relative: digest(contained(root, relative)) for relative in sorted(files)}


STEAM_HELPER = r'''# Run locally after inspecting PUBLISH.html. Never put a password in this script.
param([string]$SteamCmdPath = 'steamcmd', [string]$Login = '', [switch]$ConfirmUpload, [switch]$UseSteamCmdFallback)
$ErrorActionPreference = 'Stop'
$Bundle = $PSScriptRoot
if (Test-Path -LiteralPath (Join-Path $Bundle '.ams-publish-incomplete')) { throw 'Publish preparation is incomplete; prepare a new bundle.' }
$Metadata = Get-Content -LiteralPath (Join-Path $Bundle 'publish.json') -Raw -Encoding UTF8 | ConvertFrom-Json
if ($Metadata.Provider -ne 'SteamWorkshop') { throw 'This bundle is not a Steam upload.' }
$PackageRoot = Join-Path $Bundle 'Package'
foreach ($Entry in Get-ChildItem -LiteralPath $PackageRoot -Recurse -Force) {
    if ($Entry.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Upload package contains a link.' }
    if (-not $Entry.PSIsContainer) {
        $Relative = $Entry.FullName.Substring($PackageRoot.Length + 1).Replace('\', '/')
        if ($Relative -cnotin $Metadata.Files.PSObject.Properties.Name) { throw "Unexpected upload file: $Relative. Prepare a new bundle." }
    }
}
foreach ($File in $Metadata.Files.PSObject.Properties) {
    $Root = [IO.Path]::GetFullPath((Join-Path $Bundle 'Package')) + [IO.Path]::DirectorySeparatorChar
    $Path = [IO.Path]::GetFullPath((Join-Path $Root $File.Name))
    if (-not $Path.StartsWith($Root, [StringComparison]::OrdinalIgnoreCase)) { throw 'Invalid upload file path.' }
    if ((Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant() -ne $File.Value) { throw "Upload file changed: $($File.Name). Prepare a new bundle." }
}
$ItemId = [string]$Metadata.ExistingItemId
$VdfPath = Join-Path $Bundle 'steam_workshop_item.vdf'
if (Test-Path -LiteralPath $VdfPath) {
    $PreviousVdf = Get-Content -LiteralPath $VdfPath -Raw -Encoding UTF8
    if ($PreviousVdf -match '"publishedfileid"\s+"([1-9][0-9]*)"') {
        if ($ItemId -and $ItemId -ne $Matches[1]) { throw 'Recorded Workshop item differs from the chosen update target.' }
        $ItemId = $Matches[1]
    }
}
if (-not $ItemId) { $ItemId = '0' }
if (-not $ConfirmUpload) { throw "Review PUBLISH.html, then rerun with -ConfirmUpload. Target item: $ItemId; visibility: $($Metadata.Visibility)." }
$Python = [string]$Metadata.PythonRuntime
$MetadataTool = Join-Path $Bundle 'SteamWorkshopMetadata.py'
if (-not $UseSteamCmdFallback) {
    & $Python $MetadataTool --bundle $Bundle --upload --confirm-update
    if ($LASTEXITCODE -ne 0) { throw 'Workshop upload is incomplete. Keep this bundle and its recorded item ID; inspect the exact error above before retrying.' }
    return
}
if ($Metadata.Visibility -eq 'Preserve') { throw 'Use the native uploader to preserve visibility when updating a release.' }
if ($Metadata.Gallery) { Write-Warning 'SteamCMD only uploads the cover. Use the default Steam uploader to update gallery images.' }
& $Python $MetadataTool --bundle $Bundle --item-id $ItemId --check --require-private
if ($LASTEXITCODE -ne 0) { throw 'Steam client/account/metadata preflight failed. No content upload was started.' }
function EscapeVdf([string]$Value) { return $Value.Replace('\', '\\').Replace('"', '\"').Replace("`r", '').Replace("`n", '\n') }
$Fields = [ordered]@{appid=[string]$Metadata.GameId; publishedfileid=$ItemId; contentfolder=(Join-Path $Bundle 'Package'); visibility='2'; title=$Metadata.Title; description=$Metadata.Description; changenote=$Metadata.Changelog}
if ($ItemId -ne '0') { $Fields.Remove('visibility') }
if ($Metadata.Preview) { $Fields.previewfile=Join-Path (Join-Path $Bundle 'Package') $Metadata.Preview }
$Lines = @('"workshopitem"', '{')
foreach ($Key in $Fields.Keys) { $Lines += ('  "' + $Key + '" "' + (EscapeVdf $Fields[$Key]) + '"') }
$Lines += '}'
[IO.File]::WriteAllText($VdfPath, ($Lines -join "`n"), [Text.UTF8Encoding]::new($false))
if ([string]::IsNullOrWhiteSpace($Login)) { $Login=Read-Host 'Steam login (SteamCMD asks for password/Steam Guard if needed)' }
& $SteamCmdPath +login $Login +workshop_build_item $VdfPath +quit
if ($LASTEXITCODE -ne 0) { throw "SteamCMD failed: exit $LASTEXITCODE. Keep this bundle and inspect SteamCMD logs before retrying." }
$Updated = Get-Content -LiteralPath $VdfPath -Raw -Encoding UTF8
if ($Updated -notmatch '"publishedfileid"\s+"([1-9][0-9]*)"') { throw 'SteamCMD returned without an item ID. Publication is unconfirmed; inspect its logs.' }
$PublishedId=$Matches[1]
& $Python $MetadataTool --bundle $Bundle --item-id $PublishedId --bind-package
if ($LASTEXITCODE -ne 0) { throw 'Workshop returned an item ID, but the package reference could not be bound. Keep this VDF; do not create another item.' }
$Binding = Get-Content -LiteralPath (Join-Path $Bundle 'binding-result.json') -Raw -Encoding UTF8 | ConvertFrom-Json
if ($Binding.Changed) {
    # A new item gets its immutable ID only after the first upload. Submit the bound
    # manifest to that same private item so joins/saves can find its download source.
    & $SteamCmdPath +login $Login +workshop_build_item $VdfPath +quit
    if ($LASTEXITCODE -ne 0) { throw 'The item ID was retained, but the bound package upload failed. Retry this same bundle.' }
}
& $Python $MetadataTool --bundle $Bundle --item-id $PublishedId --confirm-update
if ($LASTEXITCODE -ne 0) { throw "Content upload completed for $PublishedId, but Atlas metadata is unconfirmed. Keep the item Private and this VDF; use the same Steam account in Steam and SteamCMD, then retry this bundle." }
$Verified = Get-Content -LiteralPath (Join-Path $Bundle 'steam-metadata-result.json') -Raw -Encoding UTF8 | ConvertFrom-Json
if ($Verified.ContentId -ne $Metadata.ContentId -or $Verified.PublishedFileId -ne $PublishedId -or $Verified.Status -ne 'upload-metadata-verified') { throw 'Workshop readback does not match the submitted item.' }
$ResultPath = Join-Path $Bundle 'upload-result.json'
$Pending = "$ResultPath.$([Guid]::NewGuid()).tmp"
try {
    $Verified | ConvertTo-Json -Depth 10 | Set-Content -LiteralPath $Pending -Encoding UTF8 -ErrorAction Stop
    if ([IO.File]::Exists($ResultPath)) { [IO.File]::Replace($Pending, $ResultPath, [System.Management.Automation.Language.NullString]::Value) }
    else { [IO.File]::Move($Pending, $ResultPath) }
} finally {
    if ([IO.File]::Exists($Pending)) { [IO.File]::Delete($Pending) }
}
Write-Host "Uploaded item $PublishedId and verified Atlas metadata. Open its page, inspect Private visibility and test a fresh download. Keep this VDF for retries; enter this ID when preparing future updates."
'''


def store_dependencies(workflow, cooker, job, manifest, provider, aliases, platform, records, *, dependency_roots=()):
    requirements = cooker["dependency_specs"](manifest["package"])
    dependencies, warnings = {}, []
    if not requirements:
        return dependencies, warnings
    resolver = workflow.DependencyResolver(job["Project"], read(Path(job["Package"]) / "ams_cooked.json"), job, dependency_roots)
    for identity, version in sorted(requirements.items()):
        package = {}
        try:
            _, dependency, kind = resolver.find(identity, version, identity)
            if kind == "bundled":
                continue
            package = dependency["package"]
        except ValueError as error:
            if identity in resolver.index[0] or identity in resolver.explicit:
                raise
            if resolver.cached and identity in resolver.cached:
                warnings.append(f"{identity}: {error}")
        artifact = package.get("artifacts", {}).get(platform, {})
        ids = store_bindings({"package": package}, platform, provider)
        for path, prepared, record in publication_records(records, identity):
            if prepared.get("Provider") != provider or str(prepared.get("ContentId", "")).casefold() != identity:
                continue
            if provider == "SteamWorkshop" and prepared.get("Platforms", ["windows"]) != [{"Win64": "windows", "Linux": "linux"}[platform]]:
                continue
            ids.add(numeric_id(record["PublishedFileId"], f"{identity} published ID"))
        if len(ids) == 1:
            dependencies[identity] = ids.pop()
        else:
            warnings.append(f"{identity}: " + ("conflicting item IDs" if ids else "no published item ID") + f" for {provider}")
    return dependencies, warnings


def add_release_sources(delivery, pins, records, settings, provider, item):
    """Attach hints for verified sibling receipts; keep the physical artifact's bindings authoritative."""
    if not pins:
        return {}
    package = delivery["package"]
    package["releaseArtifactHashes"] = pins
    own = next(iter(package["artifacts"]))
    by_wire = {STORE_PLATFORMS[target]: target for target in pins if target in STORE_PLATFORMS}
    candidates = {}
    shared = {item} if provider == "ModIo" and item else set()
    shared.update(store_bindings(delivery, own, "ModIo"))
    for path, prepared, result in publication_records(records, delivery["contentId"]):
        store = prepared.get("Provider")
        platforms = prepared.get("Platforms", [])
        if (result.get("Status") not in VERIFIED_UPLOADS.get(store, ()) or prepared.get("GameId") != settings[store]["GameId"]
                or prepared.get("ContentId") != delivery["contentId"] or prepared.get("Version") != delivery["release"]["version"]
                or len(platforms) != 1 or platforms[0] not in by_wire):
            continue
        target = by_wire[platforms[0]]
        if prepared.get("Files", {}).get("ams_cooked.json") != pins[target]:
            continue
        identity = numeric_id(result["PublishedFileId"], store + " release item")
        if prepared.get("ExistingItemId") and str(prepared["ExistingItemId"]) != identity:
            raise ValueError(f"{store} upload receipt disagrees with its prepared target in {path.parent}.")
        candidates.setdefault((target, store), set()).add(identity)
        if store == "ModIo":
            shared.add(identity)
    if len(shared) > 1:
        raise ValueError(f"Multiple mod.io pages claim this release: {', '.join(sorted(shared))}. Resolve the conflicting upload receipts.")
    if shared and provider == "ModIo" and not item:
        raise ValueError("This release already has mod.io item " + next(iter(shared)) + ". Select the same page for this platform.")
    authored = package.get("providerReferences", [])
    hints, pending = [], []
    for target in sorted(set(pins) - {own}):
        for store, aliases in STORE_ALIASES.items():
            choices = shared if store == "ModIo" else candidates.get((target, store), set())
            existing = {str(ref.get("providerId", "")) for ref in authored
                        if str(ref.get("provider", "")).strip().casefold() in aliases and ref.get("providerId")
                        and _metadata.matches_target(ref, target, package_level=True)}
            if len(choices | existing) > 1:
                raise ValueError(f"Conflicting {store} item IDs for {target}. Existing bindings were preserved.")
            if existing:
                continue
            if choices:
                hints.append(_metadata.release_reference(store, next(iter(choices)), target))
            elif store == "ModIo" and provider == "ModIo":
                pending.append(target)
    if hints:
        package.setdefault("providerReferences", []).extend(hints)
    return dict(AutomaticReleaseReferences=hints, SharedModIoPlatforms=pending)


def prepare_studio(job_path, modio_id, output):
    """Prepare a manual mod.io platform-file handoff from the studio runner's admitted cook."""
    job_path = Path(job_path).resolve(strict=True)
    job = read(job_path)
    item = numeric_id(modio_id, "Existing mod.io item ID")
    platform = job.get("TargetPlatform")
    if job.get("StudioCook") is not True or job.get("Status") != "Ready" or platform not in (set(STORE_PLATFORMS) - {"Win64", "Linux"}):
        raise ValueError("A completed studio console job is required for this platform handoff.")
    root = Path(job["Package"]).resolve(strict=True)
    if root != (job_path.parent / "Cook/Package").resolve(strict=True):
        raise ValueError("Unexpected studio cook directory.")
    base_path = Path(job["BaseReceipt"]).resolve(strict=True)
    cooker = runpy.run_path(str(Path(__file__).with_name("CookContentMod.py")))
    base = cooker["verify_studio_base"](base_path.parent.parent, job["BaseRelease"], platform, job["BaseReceiptSha256"])
    manifest, receipt, files = validate_package(root, studio_platform=platform)
    checked = job_path.parent / "receiving-game.json"
    admission = read(checked)
    receiving_base = base_path.parent / base["CookFolder"]
    if (admission != job["ReceivingGameCheck"] or digest(checked) != job["ReceivingGameCheckSha256"]
            or admission.get("Admitted") is not True or admission.get("Stage") != "PackageValidated"
            or admission.get("ContentId") != manifest["contentId"] or admission.get("Platform") != platform
            or Path(admission["Package"]).resolve() != root or Path(admission["ReceivingBase"]).resolve() != receiving_base
            or job.get("CookReceiptSha256") != files["ams_cooked.json"] or admission.get("CookReceiptSha256") != files["ams_cooked.json"]
            or admission.get("ReceivingCatalogSha256") != digest(receiving_base / "ModCompatibility.json")
            or receipt["BaseRelease"] != job["BaseRelease"] or receipt["BaseRegistrySha256"] != digest(receiving_base / "AssetRegistry.bin")):
        raise ValueError("Studio admission does not match these exact cooked bytes, base and platform.")
    workflow = load_workflow()
    if workflow.source_fingerprint(job["Plugin"]) != job["SourceFingerprint"]:
        raise ValueError("Studio source changed after the cook.")
    bound = bind_manifest(manifest, "ModIo", item)
    pins = workflow.release_artifact_hashes(job, manifest, receipt)
    project = Path(job["Project"])
    if project.suffix == ".uproject":
        project = project.parent
    settings = read(project / "Config/ModKitPublishing.json")
    release_sources = add_release_sources(bound, pins, project / "Saved/AtlasAuthoring/Publishing", settings, "ModIo", item)
    game_id = numeric_id(settings["ModIo"]["GameId"], "mod.io game ID")
    dependencies, warnings = store_dependencies(workflow, cooker, job, manifest, "ModIo",
        {"mod.io", "modio", "mod_io", "mod-io"}, platform, project / "Saved/AtlasAuthoring/Publishing")
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    archive = output / f"{receipt['PluginName']}-{platform}.zip"
    temporary = archive.with_suffix(".tmp")
    with zipfile.ZipFile(temporary, "x", zipfile.ZIP_DEFLATED, allowZip64=True) as packed:
        for relative, expected in files.items():
            path = contained(root, relative)
            if digest(path) != expected:
                raise ValueError("Studio package changed: " + relative)
            info = zipfile.ZipInfo(relative)
            info.compress_type = zipfile.ZIP_DEFLATED
            with packed.open(info, "w", force_zip64=True) as destination:
                if relative == "ams_manifest.json":
                    destination.write((json.dumps(bound, indent=2) + "\n").encode())
                else:
                    with path.open("rb") as source:
                        shutil.copyfileobj(source, destination)
    with zipfile.ZipFile(temporary) as packed:
        if packed.testzip() is not None or set(packed.namelist()) != files.keys():
            raise ValueError("The studio archive failed verification.")
    temporary.replace(archive)
    result = dict(Status="prepared-not-uploaded", Provider="ModIo", GameId=game_id, ExistingItemId=item, ContentId=manifest["contentId"],
                  Version=manifest["release"]["version"], Platforms=[STORE_PLATFORMS[platform]], Archive=archive.name,
                  ArchiveSha256=digest(archive), CookReceiptSha256=files["ams_cooked.json"],
                  ReceivingGameCheckSha256=digest(checked), Visibility="Preserve",
                  CreatorTags=manifest["profile"]["card"].get("tags", []), StoreDependencies=dependencies,
                  DependencyWarnings=warnings, MetadataBlob=json.dumps({"content_id": manifest["contentId"], "version": manifest["release"]["version"]}),
                  GameplayAcceptance="requires-device-playtest", **release_sources)
    write(output / "publish.json", result)
    return result


def store_target_path(project, settings, provider, content, platform):
    # Keep the original StoreTargets keys. mod.io shares a page across platforms.
    namespace = provider + ":" + settings[provider]["GameId"] + ":" + content
    if provider == "SteamWorkshop" and platform != "Win64":
        namespace += ":" + platform
    key = hashlib.sha256(namespace.encode()).hexdigest()
    return Path(project) / "Saved/AtlasAuthoring/StoreTargets" / (key + ".json")


def store_target(path, provider, content):
    """Include a page created just before a previous transfer was interrupted."""
    state = read(path) if path.is_file() else {}
    item = numeric_id(state.get("Item", ""), provider, optional=True)
    previous = Path(state["Bundle"]) if state.get("Bundle") else None
    if previous:
        filename, field = ("workshop-target.json", "PublishedFileId") if provider == "SteamWorkshop" else ("modio-target.json", "Id")
        if (previous / filename).is_file():
            saved = read(previous / filename)
            recorded = numeric_id(saved[field], provider)
            if saved.get("ContentId") != content or (item and recorded != item):
                raise ValueError(f"{provider} item disagrees with its creation receipt. Check {previous}.")
            item = recorded
    return item, previous


def verified_publications(project, settings, content):
    """Local delivery evidence only. A page edit or a prepared bundle is not a published file."""
    records = Path(project) / "Saved/AtlasAuthoring/Publishing"
    wire = {v: k for k, v in STORE_PLATFORMS.items()}
    for path, meta, result in publication_records(records, content):
        store = meta.get("Provider")
        platforms = meta.get("Platforms", [])
        if (result.get("Status") not in VERIFIED_UPLOADS.get(store, ()) or not result.get("PublishedFileId")
                or meta.get("GameId") != settings[store]["GameId"] or len(platforms) != 1
                or not meta.get("Version") or meta.get("ContentId") != content):
            continue
        target = wire.get(platforms[0])
        value = meta.get("Files", {}).get("ams_cooked.json")
        if target and value:
            yield path, store, target, meta, str(result["PublishedFileId"]), value


def store_bindings(manifest, platform, provider):
    package = manifest["package"]
    artifact = package.get("artifacts", {}).get(platform, {})
    groups = ((True, package.get("providerReferences", [])), (False, [*artifact.get("providerReferences", []), artifact]))
    return {numeric_id(ref["providerId"], "Manifest store item ID") for top, references in groups for ref in references
            if str(ref.get("provider", "")).strip().casefold() in STORE_ALIASES.get(provider, ()) and ref.get("providerId")
            and (provider == "ModIo" or _metadata.matches_target(ref, platform, package_level=top))}


def release_panel(project, manifest, platform, pin=""):
    """Last verified upload per store, scoped to this mod, game and selected cook target."""
    settings = read(Path(project) / "Config/ModKitPublishing.json")
    content, version = manifest["contentId"], manifest["release"]["version"]
    latest = {}
    for path, store, target, meta, item, value in verified_publications(project, settings, content):
        if platform != target:
            continue
        if meta.get("ExistingItemId") and str(meta["ExistingItemId"]) != item:
            raise ValueError(f"{store} receipt disagrees with its item ID in {path.parent}.")
        # Show the most recent upload, including a deliberate rollback to a previous version.
        stamp = (path.stat().st_mtime_ns, path.parent.name)
        if store not in latest or stamp > latest[store][0]:
            latest[store] = stamp, numeric_id(item, store), meta["Version"], value
    rows = {}
    for store, label in STORE_LABELS.items():
        _, uploaded_item, previous, previous_pin = latest.get(store, (None, "", "", ""))
        path = store_target_path(project, settings, store, content, platform)
        saved, _ = store_target(path, store, content)
        bindings = store_bindings(manifest, platform, store)
        if saved:
            bindings.add(saved)
        if uploaded_item:
            bindings.add(uploaded_item)
        conflict = len(bindings) > 1
        item = "" if conflict else next(iter(bindings), "")
        current = bool(previous and previous == version and pin and pin == previous_pin and not conflict)
        if conflict:
            status = "Check conflicting item IDs"
        elif not previous:
            status = "No local upload receipt"
        elif current:
            status = "This build uploaded"
        elif previous != version:
            status = "Different version"
        else:
            status = "Different build, increase version" if pin else "Version matches, cook unverified"
        rows[store] = dict(Item=item, Version=previous, Current=current, Status=status, Conflict=conflict)
    return dict(ContentId=content, Version=version, Platform=platform, Receipt=pin, Stores=rows)


def check_published_pins(project, manifest, pins, *, enforce=True):
    """Only completed store uploads of this version are evidence for immutable release pins."""
    settings = read(Path(project) / "Config/ModKitPublishing.json")
    published = {}
    for _, _, target, meta, _, value in verified_publications(project, settings, manifest["contentId"]):
        if meta.get("Version") == manifest["release"]["version"]:
            published.setdefault(target, set()).add(value)
    for target, pin in pins.items():
        if enforce and target in published and pin not in published[target]:
            raise ValueError(f"{target} already published with a different package. Increase the mod version before replacing it.")
    return {target: pins[target] if pins.get(target) in values else sorted(values)[0] for target, values in published.items()}


def workshop_images(package, card):
    """Keep Icon as the first choice, skipping the transparent PNGs from EnsureDefaultMediaFiles."""
    def available(relative):
        if not relative:
            return False
        path = contained(package, relative)
        if path.suffix.lower() == ".png":
            with path.open("rb") as stream:
                header = stream.read(24)
            if header.startswith(b"\x89PNG\r\n\x1a\n") and header[16:24] == bytes.fromhex("00000001 00000001"):
                return False
        return True

    gallery = list(dict.fromkeys(filter(available, card.get("previewImagePaths", []))))
    images = [("Icon", card.get("iconPath")), ("Banner", card.get("bannerPath"))]
    covers = {f"{label} — {path}": path for label, path in images if available(path)}
    covers.update({f"Gallery {i} — {path}": path for i, path in enumerate(gallery, 1)})
    return covers, gallery


def prepare(job_path, provider, existing_item_id="", confirm_existing=False, *, create_modio=False,
            update_release=False, dependency_roots=(), archived=False, game_executable="",
            workshop_cover=None, upload_gallery=True, check_only=False):
    """Run the same local publication rules for a verified Doctor job without staging or refreshing it."""
    if provider not in ("SteamWorkshop", "ModIo", "Manual"):
        raise ValueError("Choose Steam Workshop, mod.io or Manual.")
    workflow = load_workflow()
    job_path = Path(job_path).resolve(strict=True)
    if archived and provider != "Manual":
        raise ValueError("Saved builds can only be exported offline.")
    job = read(job_path) if check_only else workflow.check_ready(job_path, archived=archived)
    source = Path(job["Package"])
    manifest, receipt, files = validate_package(source)
    author_manifest = read(Path(job["Plugin"]).parent / "ams_manifest.json")
    author_manifest["package"].pop("releaseArtifactHashes", None)
    platform = receipt["Platform"]
    if platform == "Linux" and game_executable:
        job["GameExecutable"] = str(Path(game_executable).resolve(strict=True))
    verified = {} if archived else workflow.release_artifact_hashes(job, manifest, receipt)
    pins = verified or {platform: files["ams_cooked.json"]}
    published = check_published_pins(job["Project"], manifest, pins, enforce=not archived)
    summary = workflow.release_summary(job["Project"], author_manifest, receipt, job,
                                       dependency_roots=dependency_roots, verified=pins, published=published)
    if archived:
        summary["Offline archive"] = "Saved package only. The current SDK and provider inputs were not certified."
    platform_name = "Windows" if platform == "Win64" else "Linux"
    cooker = runpy.run_path(str(Path(__file__).with_name("CookContentMod.py")))
    author_manifest["package"]["artifacts"] = {platform: cooker["target_artifact"](author_manifest, platform)}
    author_manifest["package"]["artifacts"][platform]["hashSha256"] = digest(source / "ams_cooked.json")
    author_manifest["package"]["artifacts"][platform]["relativeInstallPath"] = Path(job["Plugin"]).name
    # CookContentMod derives the network contract from the feature during tag preflight.
    if author_manifest["package"].get("compatibilityHash") != manifest["package"].get("compatibilityHash"):
        cook_report = read(source.parent / "result.json")
        network_contract = cook_report.get("TagPreflight", {}).get("NetworkContract")
        if cook_report.get("Success") and network_contract:
            author_manifest["package"]["compatibilityHash"] = network_contract
    if author_manifest != manifest:
        raise ValueError("Cooked metadata differs from the saved source used for this build. Cook the mod again.")
    existing = numeric_id(existing_item_id, "Existing item ID", optional=True)
    if update_release and (not existing or not confirm_existing or provider == "Manual"):
        raise ValueError("Updating a release requires a confirmed existing store item.")
    # Match the spellings accepted by the runtime providers, including older manifests.
    aliases = STORE_ALIASES.get(provider, set())
    bound = store_bindings(manifest, platform, provider)
    if len(bound) > 1 or (existing and bound and existing not in bound):
        raise ValueError("The chosen store item differs from this mod's existing provider reference.")
    if bound and not existing:
        raise ValueError("This mod already declares item " + next(iter(bound)) + ". Enter that ID and confirm an update instead of creating a duplicate.")
    if provider == 'ModIo' and not existing and not create_modio:
        raise ValueError('Create a Private KLETKA mod page at https://mod.io/g/kletka first. Enter its numeric mod ID and confirm the target here, then prepare the ZIP. This binds the download source for joining sessions and restoring saves.')
    if existing and not confirm_existing:
        raise ValueError("Confirm that this existing store item belongs to the selected mod before preparing an update.")
    settings = read(Path(job["Project"]) / "Config/ModKitPublishing.json")
    if settings.get("SchemaVersion") != 1:
        raise ValueError("Unsupported ModKit publishing configuration.")
    game_id = numeric_id(settings[provider]["GameId"], "Store game ID") if provider != "Manual" else ""
    card = manifest["profile"]["card"]
    preview = card.get("iconPath", "")
    if provider == "ModIo":
        preview = card.get("bannerPath", "") or preview
    if provider == "SteamWorkshop":
        choices, gallery = workshop_images(source, card)
        covers = choices.values()
        preview = next(iter(covers), "") if workshop_cover is None else workshop_cover
        if preview and preview not in covers:
            raise ValueError("The chosen Workshop cover is no longer in the cooked mod. Reopen the publisher.")
    if provider != "Manual" and not preview and not (provider == "SteamWorkshop" and existing):
        raise ValueError("Add a store preview image in the Wizard and cook again before publication.")
    steam = {}
    if provider == "SteamWorkshop":
        libraries = {p.resolve() for parent in list(Path(job['GameExecutable']).resolve().parents)[:4]
                     for p in parent.glob('Engine/Binaries/ThirdParty/Steamworks/Steamv164/Win64/steam_api64.dll')}
        python = Path(job['Engine'])/'Engine/Binaries/ThirdParty/Python3/Win64/python.exe'
        if len(libraries) != 1 or not python.is_file():
            raise ValueError('The selected game must include Steamworks 1.64 and the selected Unreal installation must include Python. They finalize Workshop release metadata; prepare this bundle again after installing them.')
        library = libraries.pop()
        if not upload_gallery:
            gallery = []
        _metadata.workshop_media(source, files, preview, gallery)
        steam = dict(SteamApiLibrary=str(library), SteamApiSha256=digest(library), PythonRuntime=str(python),
                     Gallery=gallery)
    # Never share a project-wide default item ID across unrelated mods.
    records = Path(job["Project"]) / "Saved/AtlasAuthoring/Publishing"
    for path in records.glob("*/publish.json") if existing else ():
        prior = history_json(path)
        if prior.get("Provider") != provider or prior.get("ContentId") == manifest["contentId"]:
            continue
        prior_ids = {prior.get("ExistingItemId")}
        upload_result = path.with_name("upload-result.json")
        if upload_result.is_file():
            prior_ids.add(history_json(upload_result).get("PublishedFileId"))
        if existing in prior_ids:
            raise ValueError("This store item ID is already bound to another mod in this ModKit.")
    delivery = bind_manifest(manifest, provider, existing) if existing and aliases else manifest
    release_sources = add_release_sources(delivery, verified, records, settings, provider, existing)
    if provider != "Manual":
        tags = card.get("tags", [])
        if not isinstance(tags, list) or not all(isinstance(value, str) for value in tags):
            raise ValueError("Creator tags must be a list of strings.")
        dependencies, warnings = store_dependencies(workflow, cooker, job, manifest, provider, aliases, platform, records, dependency_roots=dependency_roots)
    if check_only:
        return dict(Platform=platform, ReleaseSummary=summary, DependencyWarnings=warnings if provider != "Manual" else [],
                    Receipt=files["ams_cooked.json"], Provider=provider, ContentId=manifest["contentId"])
    bundle = records / (manifest["package"]["pluginName"] + "-" + uuid.uuid4().hex)
    bundle.mkdir(parents=True)
    marker = bundle / ".ams-publish-incomplete"
    marker.write_text("Preparation is incomplete; do not upload this directory.\n", encoding="utf-8")
    target = bundle / "Package"
    for relative, expected in files.items():
        destination = target / relative; destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(contained(source, relative), destination)
        if digest(destination) != expected:
            raise ValueError("Package changed while preparing publication: " + relative)
    if verified or (existing and aliases):
        write(target/'ams_manifest.json', delivery)
        files['ams_manifest.json']=digest(target/'ams_manifest.json')
    metadata = dict(SchemaVersion=1, Status="prepared-not-uploaded", Provider=provider, GameId=game_id,
                    ExistingItemId=existing, ContentId=manifest["contentId"], Version=manifest["release"]["version"],
                    Title=manifest["profile"]["displayName"], Summary=card["shortDescription"],
                    Description=card.get("description", "") or card["shortDescription"],
                    Changelog=manifest["release"].get("changelog", ""), Preview=preview,
                    Visibility="Preserve" if update_release else "Private", Platforms=[platform_name.lower()], BaseRelease=receipt["BaseRelease"],
                    BaseRegistrySha256=receipt["BaseRegistrySha256"], Files=files,
                    SourceJob=str(job_path), GameplayAcceptance="not-certified-by-preparation",
                    ReleaseSummary=summary, OfflineArchive=archived, **steam, **release_sources)
    if provider != "Manual":
        metadata["CreatorTags"] = sorted({value.strip() for value in tags if value.strip()})
        metadata.update(StoreDependencies=dependencies, DependencyWarnings=warnings)
        if provider == "SteamWorkshop":
            metadata["CatalogTags"] = settings[provider].get("CatalogTags", [])
    if provider in ("ModIo", "Manual"):
        archive = bundle / (manifest["package"]["pluginName"] + "-" + platform_name + ".zip")
        with zipfile.ZipFile(archive, "x", zipfile.ZIP_DEFLATED, allowZip64=True) as output:
            for relative in files:
                output.write(target / relative, relative)
        with zipfile.ZipFile(archive) as output:
            if output.testzip() is not None or set(output.namelist()) != set(files):
                raise ValueError("Prepared archive verification failed.")
        metadata.update(Archive=archive.name, ArchiveSha256=digest(archive))
    if provider == "SteamWorkshop":
        (bundle / "upload_steam_workshop.ps1").write_text(STEAM_HELPER, encoding="utf-8")
        shutil.copy2(Path(__file__).with_name('SteamWorkshopMetadata.py'), bundle/'SteamWorkshopMetadata.py')
    if provider == "ModIo":
        metadata["MetadataBlob"] = json.dumps({"content_id": metadata["ContentId"], "version": metadata["Version"]}, separators=(",", ":"))
    write(bundle / "publish.json", metadata)
    esc = html.escape
    if provider == "SteamWorkshop":
        instructions = '''<ol><li>Start Steam and sign in with the account that owns this mod's Workshop item. The installed game's Steamworks library uploads the content and Atlas metadata; no separate SDK, SteamCMD installation or developer key is required.</li>
<li>Run <code>upload_steam_workshop.ps1 -ConfirmUpload</code> from this folder. It uses the already signed-in Steam client. No password belongs in the ModKit. New item IDs are recorded before uploading; retry this same folder after an interruption.</li>
<li>The helper checks the Steam client before uploading, then writes and reads back <code>content_id</code> and <code>ams_version</code>. Keep the item Private if this fails; retry this same folder. SteamCMD completion alone is not a successful Atlas publication.</li>
<li>Open the item URL recorded in <code>upload-result.json</code>. Confirm the upload, accept any Workshop agreement yourself and inspect visibility. The helper creates new items privately. Update Existing Release retains the visibility of an existing page.</li>
<li>Retain <code>workshop-target.json</code> and <code>upload-result.json</code>; use the recorded item ID when preparing future versions.</li>
<li>The default uploader updates the Workshop cover and matching gallery image slots in order. It keeps existing videos and any extra images. Review Preview and Gallery in publish.json before uploading.</li>
<li>Advanced fallback: <code>-UseSteamCmdFallback -SteamCmdPath "path/to/steamcmd.exe"</code> uses SteamCMD and uploads only the cover for store media. A new item needs two transfers to bind its returned ID; retain its VDF. The normal route above binds the ID before its first content upload.</li></ol>'''
        store = "https://steamcommunity.com/app/" + game_id + "/workshop/"
    elif provider == "ModIo":
        store = settings["ModIo"]["CreatorUrl"]
        if not store.startswith("https://mod.io/"):
            raise ValueError("The ModKit mod.io creator link must use https://mod.io/.")
        instructions = f'''<ol><li>Open the mod.io link below and sign in with the mod owner's account. {'Open existing item ' + esc(existing) + '; do not create another item.' if existing else 'Create a mod page for KLETKA, using the title, summary and preview from publish.json.'}</li>
<li>{("Keep the current page visibility." if update_release else "Choose Private visibility.")} In the file manager, upload <code>{esc(metadata['Archive'])}</code> as one file, version <code>{esc(metadata['Version'])}</code>, platform <strong>{platform_name} only</strong>. The archive already contains the manifest at its root; do not zip this whole handoff folder.</li>
<li>In the mod page's <strong>Metadata</strong> tab, merge the fields from <code>{esc(metadata['MetadataBlob'])}</code> into the existing <strong>Metadata blob</strong> and save it. Keep the existing fields when editing a release. This publishes the stable ContentId used by in-game catalog discovery.</li>
<li>Wait for upload and processing to finish. Check the file version, {platform_name} availability and mod visibility on the website. Record the numeric mod ID for future updates. Authentication, processing and moderation can fail independently of this local preparation.</li>
<li>A Steam-only page is not a mod.io mirror. Keep the same canonical ContentId when publishing the same mod on both services; each platform needs its own compatible cooked artifact.</li></ol>'''
    else:
        store = ""
        instructions = f"<p>Deliver <code>{esc(metadata['Archive'])}</code> to your tester. It contains only the verified game package. Manual handoff does not make the mod available in online store catalogs.</p>"
    page = f'''<!doctype html><html lang="en"><meta charset="utf-8"><title>Publish {esc(metadata['Title'])}</title>
<style>body{{background:#17191d;color:#eee;font:17px/1.6 system-ui;max-width:960px;margin:48px auto;padding:0 24px}}a{{color:#8ac6ff}}code{{background:#292e36;padding:2px 5px;overflow-wrap:anywhere}}li{{margin:12px 0}}.state{{border-left:4px solid #e5b34f;padding:12px 20px;background:#24272d}}</style>
<h1>{esc(metadata['Title'])} — {esc(provider)}</h1><p class="state"><strong>Prepared locally. Not uploaded.</strong> The build's files and archive were checked. Playing the mod, downloading it from the store and joining a session are separate checks.</p>
<p>Content ID: <code>{esc(metadata['ContentId'])}</code><br>Version: <code>{esc(metadata['Version'])}</code><br>Game base: <code>{esc(metadata['BaseRelease'])}</code><br>Update target: <code>{esc(existing) if existing else 'New item'}</code></p>
<h2>Release summary</h2><dl>{''.join('<dt>' + esc(k) + '</dt><dd>' + esc(v) + '</dd>' for k,v in metadata['ReleaseSummary'].items())}</dl>
<h2>Upload</h2>{instructions}{('<p><a href="' + esc(store, quote=True) + '">Open store</a></p>') if store else ''}
<h2>Before making it public</h2><ol><li>Install and enable it in the matching game; play its actual content.</li><li>Download it to a clean test installation from the intended store. A local copy does not prove the online upload works.</li><li>Test hosting and joining with the required mods, and save/reload with this mod enabled and missing.</li><li>Check update version and dependency compatibility. Keep previous mod.io files if older saves still need them; Workshop usually supplies the current item, so an old save may not have a downloadable exact version.</li></ol>
<h2>Publishing the same mod to both stores</h2><p>Prepare both publications from the same successful cook job for this platform. Keep the same ContentId, version and cooked payload; each store assigns its own numeric item ID. Workshop's uploader publishes the searchable <code>atlas_content_id</code> key automatically. For mod.io, save the Metadata blob above. Record both item references in future source manifests.</p>
<p>After adding a verified target, prepare and update each earlier platform file again so every platform advertises its peers. Keep the ContentId, version, original cooked containers and receipt for each target.</p>
<p>After the player approves downloading, the game can try another permitted store by stable ID if the first source is unavailable. It verifies the required version and target-platform checksum before activation. Missing files, private access restrictions, ambiguous IDs and incompatible versions remain explicit failures. A console cannot use a Windows artifact or Steam Workshop. Do not change a release's payload while reusing its version label.</p>
<p>Only {platform_name} was built. Do not mark this file as a console build. After the checks, change store visibility deliberately. Keep <code>publish.json</code>, the archive and the upload result for this version.</p></html>'''
    page = page.removesuffix("</html>") + "<h2>Release checks</h2><dl>" + "".join(
        f"<dt>{html.escape(label)}</dt><dd>{html.escape(value)}</dd>" for label, value in summary.items()) + "</dl></html>"
    (bundle / "PUBLISH.html").write_text(page, encoding="utf-8")
    # Recheck before marking complete. No new helper files enter the game payload.
    _, _, copied_files = validate_package(target)
    if copied_files != files:
        raise ValueError("Prepared payload no longer matches its verified input.")
    marker.unlink()
    return dict(Bundle=str(bundle), Guide=str(bundle / "PUBLISH.html"), **metadata)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--job", required=True, type=Path)
    parser.add_argument("--provider", required=True, choices=("SteamWorkshop", "ModIo", "Manual"))
    parser.add_argument("--existing-item-id", default="")
    parser.add_argument("--confirm-existing", action="store_true")
    parser.add_argument("--dependency-folder", type=Path)
    parser.add_argument("--archived", action="store_true")
    parser.add_argument("--game", default="")
    parser.add_argument("--result", type=Path)
    args = parser.parse_args()
    result = prepare(args.job, args.provider, args.existing_item_id, args.confirm_existing,
                     dependency_roots=[args.dependency_folder] if args.dependency_folder else (),
                     archived=args.archived, game_executable=args.game)
    if args.result:
        write(args.result, result)
    print(json.dumps(result, indent=2))
