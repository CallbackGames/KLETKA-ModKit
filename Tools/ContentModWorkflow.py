# Copyright Callback LLP. All Rights Reserved.
"""Local ModKit cook jobs. Editor UI supplies only a feature and compatible game executable.

The canonical cooker and native installer retain ownership of packaging and installation.
A launch receipt proves process creation, never gameplay or multiplayer acceptance.
"""
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys
import time
import uuid


@contextmanager
def file_lock(path):
    # Windows releases the byte-range lock even if the cook process is terminated.
    import msvcrt
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as lock:
        if lock.tell() == 0: lock.write(b"0"); lock.flush()
        lock.seek(0)
        try: msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc: raise ValueError("Another content cook is running for this ModKit. Inspect its build status before starting another.") from exc
        try: yield
        finally:
            lock.seek(0); msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def cook_lock(project):
    return file_lock(Path(project) / "Saved/AtlasAuthoring/cook.lock")


def read_job(path):
    """Report lost workers without rewriting the state of a racing worker."""
    path = Path(path)
    data = read(path)
    if data.get("Status") not in ("starting", "cooking"):
        return data
    lock = path.with_name("worker.lock")
    if not lock.exists() and time.time() - path.stat().st_mtime < 30:
        return data
    # Jobs started before per-attempt locks use the SDK-wide cook lock.
    try:
        with file_lock(lock) if lock.exists() else cook_lock(data.get("Project", path.parent)):
            data = read(path)
            if data.get("Status") in ("starting", "cooking"):
                data.update(Status="failed", Error=f"Build interrupted during {data.get('Stage', data['Status'])}. "
                            f"Choose Rebuild Mod. Log: {path.with_name('worker.log')}")
    except ValueError:
        pass  # The worker owns the lock.
    return data


def read(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"{path}: {exc}") from exc


def digest(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""): h.update(block)
    return h.hexdigest()


def write(path, data):
    path = Path(path)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)


def game_content_files(executable):
    """Locate packaged containers beside either the bootstrap or target executable."""
    roots = set()
    for parent in list(Path(executable).resolve(strict=True).parents)[:4]:
        for candidate in (parent / "Content/Paks", parent / "KLETKA/Content/Paks"):
            if candidate.is_dir(): roots.add(candidate.resolve())
    if len(roots) > 1:
        raise ValueError("Multiple game container directories match this executable.")
    return sorted(p for root in roots for p in root.iterdir()
                  if p.is_file() and p.suffix.lower() in (".pak", ".utoc", ".ucas"))


def game_content_fingerprint(executable):
    return {str(path): digest(path) for path in game_content_files(executable)}


def game_file_hashes(paths, previous=None):
    """Reuse known hashes only for local playtests; releases always read every byte."""
    snapshot = {}
    def stamp(path):
        stat = path.stat()
        return [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns]
    for path in dict.fromkeys(paths):
        key = str(path)
        before = stamp(path)
        cached = (previous or {}).get(key, {})
        fingerprint = cached.get("Sha256") if cached.get("Stamp") == before else None
        if not fingerprint:
            fingerprint = digest(path)
            if stamp(path) != before:
                raise ValueError(f"Game file changed during verification: {path}. Retry after the update finishes.")
        snapshot[key] = {"Sha256": fingerprint, "Stamp": before}
    return snapshot


def game_registry(executable, project=None, engine=None):
    executable = Path(executable).resolve(strict=True)
    if executable.suffix.lower() != ".exe":
        raise ValueError("Choose the installed game's Windows executable.")
    candidates = set()
    for parent in list(executable.parents)[:4]:
        for candidate in (parent / "AssetRegistry.bin", parent / "KLETKA/AssetRegistry.bin"):
            if candidate.is_file(): candidates.add(candidate.resolve())
    if len(candidates) == 1:
        return candidates.pop()
    if candidates:
        raise ValueError("Multiple game AssetRegistry.bin files match this executable.")
    if project is None or engine is None:
        raise ValueError("The game registry is packaged. Use Cook Mod in the ModKit editor to read it.")
    tool = Path(engine) / "Binaries/Win64/UnrealPak.exe"
    if not tool.is_file():
        raise ValueError("The editor's UnrealPak tool is unavailable: " + str(tool))
    packages = [p for p in game_content_files(executable) if p.suffix.lower() == ".pak"]
    if not packages:
        raise ValueError("No game packages found beside this executable. Choose KLETKA's packaged executable.")
    root = Path(project) / "Saved/AtlasAuthoring/GameRegistries" / uuid.uuid4().hex
    root.mkdir(parents=True)
    for index, package in enumerate(packages):
        destination = root / str(index)
        destination.mkdir()
        with (root / (str(index) + ".log")).open("w", encoding="utf-8") as log:
            result = subprocess.run([str(tool), str(package), "-Extract", str(destination),
                                     "-Filter=*AssetRegistry.bin"], stdout=log, stderr=subprocess.STDOUT,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if result.returncode != 0:
            raise ValueError("Cannot read the packaged game registry. Diagnostics: " + str(root))
        for candidate in destination.rglob("AssetRegistry.bin"):
            if candidate.name == "AssetRegistry.bin" and candidate.resolve().is_relative_to(root.resolve()):
                candidates.add(candidate.resolve())
    hashes = {digest(p) for p in candidates}
    if len(hashes) != 1:
        raise ValueError("The game packages do not contain one unambiguous registry; a patch or encrypted package may require a matching ModKit release. Diagnostics: " + str(root))
    return sorted(candidates)[0]


def game_binary(executable):
    """Resolve KLETKA's packaged target when the user selected its bootstrap executable."""
    selected = Path(executable).resolve(strict=True)
    target_dir = selected.parent / "KLETKA/Binaries/Win64"
    if not target_dir.is_dir():
        return selected
    candidates = [target_dir / name for name in ("KLETKA.exe", "KLETKA-Win64-Shipping.exe")
                  if (target_dir / name).is_file()]
    if len(candidates) != 1:
        raise ValueError("Cannot identify one packaged game target. Select its executable in KLETKA/Binaries/Win64.")
    return candidates[0].resolve(strict=True)


def game_catalog_fingerprint(binary):
    root = Path(binary).parent.parent.parent / "Build/ModCompatibility"
    return {name: digest(root / name) for name in ("Current.json", "NativeContracts.json", "Legacy.json") if (root / name).is_file()}


def select_base(project, executable, engine=None):
    registry = game_registry(executable, project, engine)
    game_hash = digest(registry)
    binary_hash = digest(game_binary(executable))
    releases = Path(project) / "Releases"
    candidates = []
    for receipt in sorted(releases.glob("*/cooking-base.json")):
        data = read(receipt)
        if data.get("SchemaVersion") != 1 or data.get("Platform") != "Win64":
            continue
        if data.get("Release") != receipt.parent.name:
            raise ValueError("Cooking-base directory and release identity disagree: " + str(receipt))
        files = {}
        for entry in data.get("Files", []):
            if not (receipt.parent / entry["Path"]).resolve().is_relative_to(receipt.parent.resolve()):
                raise ValueError("Delivered cooking base was changed: " + str(receipt))
            files[entry["Path"]] = entry["Sha256"]
        if not {"Windows/AssetRegistry.bin", "Windows/Metadata/DevelopmentAssetRegistry.bin"} <= files.keys():
            continue
        registry_matches = files["Windows/AssetRegistry.bin"] == game_hash
        binary_matches = any(isinstance(build, dict) and build.get("Sha256") == binary_hash
                             for build in data.get("GameExecutables", []))
        releases_dates = re.findall(r"20\d{6}", receipt.parent.name)
        date = max(releases_dates, default="")
        candidates.append((registry_matches and binary_matches, registry_matches, date, data["Release"]))
    if not candidates:
        raise ValueError("This ModKit has no complete Windows cooking base. Restore its original Releases directory.")
    exact, _, _, release = max(candidates)
    selected = releases / release
    for entry in read(selected / "cooking-base.json")["Files"]:
        source = (selected / entry["Path"]).resolve()
        if not source.is_relative_to(selected.resolve()) or not source.is_file() or digest(source) != entry["Sha256"]:
            raise ValueError("Delivered cooking base was changed: " + str(source))
    warning = "" if exact else (
        f"The installed game differs from the delivered cooking base {release}. "
        "The mod will be cooked against that base. The game checks the resulting dependencies when installing the mod."
    )
    index = Path(project) / "Config/ModKitCookingBases.json"
    if not exact and index.is_file():
        for base in read(index)["Bases"]:
            if (base["Platform"] == "Win64" and any(build.get("Sha256") == binary_hash for build in base["GameExecutables"])
                    and not (releases / base["Release"] / "cooking-base.json").is_file()):
                warning += f" To install the matching older base run .\\Update-ModKit.ps1 -CookingBase {base['Release']}."
                break
    return release, registry, game_hash, warning


NON_COOK_DIRECTORIES = {"intermediate", "saved", "binaries", "deriveddatacache", "docs", "sourceart"}
VCS_METADATA = {".git", ".svn", ".hg", ".gitignore", ".gitattributes", ".gitmodules", ".hgignore", ".p4ignore"}
AUTHOR_DOCUMENTS = {"readme", "notes", "changelog", "license"}


def cook_input(relative):
    path = Path(relative)
    if path.parts[0].casefold() in NON_COOK_DIRECTORIES or any(p.casefold() in VCS_METADATA for p in path.parts):
        return False
    return not (len(path.parts) == 1 and path.stem.casefold() in AUTHOR_DOCUMENTS
                and path.suffix.casefold() in (".md", ".txt"))


def source_fingerprint(plugin, *, skipped=None):
    root = Path(plugin).parent
    files = {}
    for directory, children, names in os.walk(root):
        parent = Path(directory)
        for name in list(children):
            if name.casefold() in VCS_METADATA or (parent == root and name.casefold() in NON_COOK_DIRECTORIES):
                children.remove(name)
                if skipped is not None:
                    skipped.append((parent / name).relative_to(root).as_posix() + "/")
        for name in names:
            path = parent / name
            relative = path.relative_to(root)
            if cook_input(relative):
                files[relative.as_posix()] = digest(path)
            elif skipped is not None:
                skipped.append(relative.as_posix())
    return files


def sources_match(job):
    recorded = {key: value for key, value in job["SourceFingerprint"].items() if cook_input(key)}
    return source_fingerprint(job["Plugin"]) == recorded


def verify_cook_inputs(job, project, receipt):
    root = Path(project).resolve()
    expected = receipt.get("SdkReleaseManifestSha256")
    if not expected and receipt.get("SchemaVersion", 0) < 3:
        return  # Legacy package without a recorded SDK.
    sdk = root / "Config/ModKitReleaseManifest.json"
    if not sdk.is_file() or digest(sdk) != expected:
        raise ValueError("The ModKit release changed. Rebuild Mod or export the saved build offline.")
    report = read(Path(job["CookRoot"]) / "result.json")
    if not report.get("Success") or (report.get("CookedProviderPackages") and "UsedProviderAssets" not in report):
        raise ValueError("Missing provider evidence. Rebuild Mod.")
    for relative, expected in report.get("UsedProviderAssets", {}).items():
        path = (root / relative).resolve()
        if not path.is_relative_to(root / "Plugins/GameFeatures") or not path.is_file() or digest(path) != expected:
            raise ValueError(f"Imported provider asset changed or missing: {relative}. Rebuild Mod.")


def can_reuse_cook(job, project, engine):
    if job.get("Status") not in ("cooked", "installed", "launched-unverified"):
        return False
    try:
        if Path(job["Engine"]).resolve() != Path(engine).resolve().parent or not sources_match(job):
            return False
        receipt = read(Path(job["Package"]) / "ams_cooked.json")
        if not receipt.get("SdkReleaseManifestSha256"):
            return False
        verify_cook_inputs(job, project, receipt)
    except (OSError, ValueError, KeyError):
        return False
    return True


def require_modkit(project):
    """Recognize the delivered product; the staging deletion marker is never shipped."""
    root = Path(project)
    receipt = root / "Config/ModKitReleaseManifest.json"
    if not (root / "KLETKA_ModKit.uproject").is_file() or not receipt.is_file():
        raise ValueError("Cook & Test requires a delivered ModKit project and its release manifest. The game workspace uses its release pipeline.")
    release = read(receipt)
    if release.get("SchemaVersion") != 1 or release.get("DistributionKind") not in ("NativeSdk", "BlueprintBinary", "SourceReference"):
        raise ValueError("Unsupported ModKit release manifest. Install the matching ModKit release.")


def linux_base(project, path):
    releases = (Path(project) / "Releases").resolve()
    selected = (Path(project) / path).resolve(strict=True)
    data = read(selected)
    if (selected.parent.parent != releases or selected.name != "cooking-base.json"
            or data.get("Release") != selected.parent.name or data.get("Platform") != "Linux" or data.get("SchemaVersion") != 1):
        raise ValueError("Select cooking-base.json in one of this ModKit's delivered Linux releases.")
    files = {entry["Path"]: entry["Sha256"] for entry in data["Files"]}
    if not {"Linux/AssetRegistry.bin", "Linux/Metadata/DevelopmentAssetRegistry.bin", "Linux/ModCompatibility.json"} <= files.keys():
        raise ValueError("Incomplete Linux cooking base: " + str(selected))
    for relative, expected in files.items():
        source = (selected.parent / relative).resolve(strict=True)
        if not source.is_relative_to(selected.parent) or digest(source) != expected:
            raise ValueError("Linux cooking base changed: " + str(source))
    return selected.parent.name, selected.parent / "Linux/AssetRegistry.bin", files["Linux/AssetRegistry.bin"], ""


def start(project, plugin, engine, executable, linux_receipt=""):
    project, plugin, engine = (Path(p).resolve(strict=True) for p in (project, plugin, engine))
    executable = Path(executable).resolve(strict=True) if executable else None
    require_modkit(project)
    if not plugin.is_relative_to(project / "Plugins/GameFeatures") or plugin.suffix != ".uplugin":
        raise ValueError("Choose a Game Feature belonging to this ModKit.")
    with cook_lock(project): pass
    python = engine / "Binaries/ThirdParty/Python3/Win64/python.exe"
    if not python.is_file(): raise ValueError("The selected editor's bundled Python runtime is unavailable.")
    output = project / "Saved/AtlasAuthoring/Builds" / (plugin.stem + "-" + uuid.uuid4().hex)
    output.mkdir(parents=True)
    job = dict(SchemaVersion=1, Status="starting", Project=str(project), Plugin=str(plugin),
               TargetPlatform="Linux" if linux_receipt else "Win64", Engine=str(engine.parent),
               GameExecutable=str(executable or ""), LinuxReceipt=str(linux_receipt or ""),
               BaseRelease=Path(linux_receipt).parent.name if linux_receipt else "", CookRoot=str(output / "Cook"))
    path = output / "job.json"
    write(path, job)
    command = [str(python), "-X", "utf8", str(project / "Tools/ContentModWorkflow.py"), "--job", str(path)]
    try:
        with (output / "worker.log").open("w", encoding="utf-8") as log:
            subprocess.Popen(command, cwd=project, stdout=log, stderr=subprocess.STDOUT,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception as exc:
        job.update(Status="failed", Error=str(exc)); write(path, job); raise
    return path


def worker(path):
    path = Path(path).resolve(strict=True)
    with file_lock(path.with_name("worker.lock")):
        return run_worker(path)


def inspect_inputs(job):
    project, plugin = Path(job["Project"]), Path(job["Plugin"])
    engine = Path(job["Engine"]) / "Engine"
    executable = Path(job["GameExecutable"]) if job["GameExecutable"] else None
    linux_receipt = job.get("LinuxReceipt")
    release, registry, registry_hash, warning = (linux_base(project, linux_receipt) if linux_receipt else select_base(project, executable, engine))
    binary = game_binary(executable) if executable else None
    containers = game_content_files(executable) if executable and not linux_receipt else []
    game_hashes = game_file_hashes([*containers, executable, binary]) if executable else {}
    job.update(GameExecutableSha256=game_hashes[str(executable)]["Sha256"] if executable else "",
               GameBinary=str(binary or ""), GameBinarySha256=game_hashes[str(binary)]["Sha256"] if binary else "",
               GameRegistry=str(registry), GameRegistrySha256=registry_hash, BaseRelease=release, BaseWarning=warning,
               GameContentFingerprint={str(p): game_hashes[str(p)]["Sha256"] for p in containers}, GameFileHashCache=game_hashes,
               GameCatalogFingerprint=game_catalog_fingerprint(binary) if binary else {},
               SourceFingerprint=source_fingerprint(plugin))


def run_worker(path):
    job = read(path)
    if job["Status"] != "starting": raise ValueError("This job has already started; retain it and create a new attempt.")
    project = Path(job["Project"])
    try:
        job.update(Status="cooking", Stage="checking base and source", WorkerPid=os.getpid())
        write(path, job)
        inspect_inputs(job)
        job["Stage"] = "cooking"
        write(path, job)
        descriptors = list(project.glob("*.uproject"))
        if len(descriptors) != 1: raise ValueError("Expected one ModKit project descriptor.")
        command = [sys.executable, "-X", "utf8", str(project / "Tools/CookContentMod.py"),
                   "--sdk-project", str(descriptors[0]), "--plugin", job["Plugin"],
                   "--engine-root", job["Engine"], "--base-release-root", str(project / "Releases"),
                   "--base-release", job["BaseRelease"], "--output", job["CookRoot"], "--platform", job.get("TargetPlatform", "Win64")]
        with cook_lock(project):
            code = subprocess.call(command)
        result_path = Path(job["CookRoot"]) / "result.json"
        report = read(result_path) if result_path.is_file() else {}
        if code != 0 or not report.get("Success"):
            raise ValueError(f"{report.get('Stage', 'Cook setup')}: {report.get('Failure') or 'See ' + str(path.parent / 'worker.log')}")
        if not sources_match(job):
            raise ValueError("Source files changed during cook. Save the feature and start a new build.")
        job["Stage"] = "validating package"
        write(path, job)
        job.update(Status="cooked", Package=str(Path(job["CookRoot"]) / "Package"))
        try:
            job["ReceivingGameCheck"] = check_receiving_game(job, descriptors[0], path.parent / "ReceivingGame")
        except (OSError, ValueError) as exc:
            job["ReceivingGameCheck"] = {"Admitted": None, "Stage": "RunAdmissionCheck", "Reason": str(exc)}
    except Exception as exc:
        job.update(Status="failed", Error=str(exc))
    job.pop("Stage", None)
    if job["Status"] == "cooked" and job["ReceivingGameCheck"].get("Admitted") is True:
        try:
            select_release(path, first=True, completed_job=job)
        except (ValueError, KeyError, OSError) as exc:
            job["SelectionWarning"] = str(exc)
            print("Release selection: " + str(exc))
    write(path, job)
    return job["Status"] == "cooked"


def check_receiving_game(job, descriptor, directory):
    """Read-only admission against the game chosen in the wizard. Never mounts or changes the package."""
    directory.mkdir(parents=True, exist_ok=True)
    platform = job.get("TargetPlatform", "Win64")
    if platform == "Linux":
        catalog = Path(job["GameRegistry"]).with_name("ModCompatibility.json")
    else:
        catalog = Path(job["GameBinary"]).parent.parent.parent / "Build/ModCompatibility/Current.json"
    if not catalog.is_file():
        return {"Admitted": None, "Stage": "ReadGameCatalog", "Reason": "The selected game has no compatibility catalog."}
    shutil.copyfile(job["GameRegistry"], directory / "AssetRegistry.bin")
    shutil.copyfile(catalog, directory / "ModCompatibility.json")
    companion = catalog.with_name("NativeContracts.json")
    copied = directory / companion.name
    if companion.is_file():
        shutil.copyfile(companion, copied)
    elif copied.is_file():
        copied.unlink()
    report = directory / "admission.json"
    report.unlink(missing_ok=True)
    log = directory / "admission.log"
    command = [str(Path(job["Engine"]) / "Engine/Binaries/Win64/UnrealEditor-Cmd.exe"), str(descriptor),
               "-run=AtlasModCookContract", "-PlatformKey=" + platform, "-Base=" + str(directory),
               "-CheckPackage=" + job["Package"], "-Output=" + str(report), "-abslog=" + str(log),
               "-UserDir=" + str(directory / "User"), "-nullrhi", "-unattended", "-nop4", "-multiprocess"]
    legacy = catalog.with_name("Legacy.json")
    if legacy.is_file():
        command.append("-LegacyRules=" + str(legacy))
    with (directory / "console.log").open("w", encoding="utf-8") as console:
        code = subprocess.call(command, stdout=console, stderr=subprocess.STDOUT)
    if report.is_file():
        result = read(report)
        if result.get("Admitted") is False or (code == 0 and result.get("Admitted") is True):
            return result
    return {"Admitted": None, "Stage": "RunAdmissionCheck", "Reason": f"Editor exited with code {code}. See {log}."}


def dependency_sources(project):
    project = Path(project)
    sources, unidentified = {}, []
    bundled = project / "Config/ModKitBundledContent"
    manifests = list(bundled.glob("*.json"))
    for folder, children, names in os.walk(project / "Plugins/GameFeatures"):
        if "ams_manifest.json" in names:
            manifests.append(Path(folder) / "ams_manifest.json")
            children.clear()
        elif any(name.casefold().endswith(".uplugin") for name in names):
            children.clear()
    for path in sorted(manifests):
        try:
            data = read(path)
            identity = data.get("contentId") if isinstance(data, dict) else None
            if not isinstance(identity, str) or not identity.strip():
                raise ValueError(f"{path}: missing contentId")
        except (OSError, ValueError) as error:
            unidentified.append(str(error))
            continue
        sources.setdefault(identity.casefold(), []).append((path, data, path.parent == bundled))
    return sources, unidentified


def dependency_candidate(index, identity, route):
    sources, unidentified = index
    candidates = sources.get(identity, [])
    if not candidates:
        detail = "\nManifests with unreadable identities:\n" + "\n".join(unidentified) if unidentified else ""
        raise ValueError(f"Missing dependency {route}. Select its cooked package in Test Dependency Folder, or install and cook its authoring source.{detail}")
    if len(candidates) != 1:
        raise ValueError(f"Duplicate content ID on {route}: " + ", ".join(str(entry[0]) for entry in candidates))
    return candidates[0]


def resolve_dependency(index, identity, version, route):
    path, data, bundled = dependency_candidate(index, identity, route)
    package, release = data.get("package"), data.get("release")
    if (not isinstance(package, dict) or not isinstance(release, dict) or not isinstance(release.get("version"), str)
            or (bundled and package.get("distribution") != "Bundled")
            or (not bundled and not isinstance(package.get("pluginName"), str))):
        raise ValueError(f"Invalid dependency {route}: check package and release fields in {path}.")
    actual = release["version"]
    if version and version != actual:
        raise ValueError(f"{route} requires version {version}; available version is {actual} in {path}.")
    return path, data, bundled


def binary_dependency_index(roots):
    packages = {}
    for root in dict.fromkeys(Path(p).resolve() for p in roots):
        for folder, children, names in os.walk(root):
            if "ams_manifest.json" not in names:
                continue
            children.clear()
            path = Path(folder)
            if not (path / "ams_cooked.json").is_file():
                continue
            try:
                manifest = read(path / "ams_manifest.json")
                identity = manifest["contentId"].casefold()
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                continue
            packages.setdefault(identity, {})[path] = manifest
    return packages


def binary_dependency(candidates, version, route, target_receipt, job):
    validate = runpy.run_path(str(Path(__file__).with_name("PublishContentMod.py")))["validate_package"]
    matches, errors = {}, []
    for path, data in candidates.items():
        try:
            if version and data["release"]["version"] != version:
                raise ValueError(f"requires version {version}, found {data['release']['version']}")
            receipt = read(path / "ams_cooked.json")
            if receipt["Platform"] != target_receipt["Platform"]:
                raise ValueError(f"requires {target_receipt['Platform']}, found {receipt['Platform']}")
            verified, receipt, files = validate(path)
            if job:
                directory = Path(job["CookRoot"]).parent / "DependencyAdmission" / files["ams_cooked.json"]
                result = check_receiving_game(dict(job, Package=str(path)),
                    Path(job["Project"]) / "KLETKA_ModKit.uproject", directory)
                if result.get("Admitted") is not True:
                    raise ValueError(f"{result.get('Stage', 'Admission')}: {result.get('Reason', 'No admission result')}")
            elif receipt["BaseRegistrySha256"] != target_receipt["BaseRegistrySha256"]:
                raise ValueError("the receiving game must verify this package against its cooking base")
            # Store references may differ between identical local copies.
            package = dict(verified["package"])
            for field in ("providerReferences", "releaseArtifactHashes", "artifacts"):
                package.pop(field, None)
            key = (verified["release"]["version"], files["ams_cooked.json"], json.dumps(package, sort_keys=True))
            matches[key] = (path, verified)
        except (OSError, ValueError, KeyError, TypeError) as error:
            errors.append(f"{path}: {error}")
    if len(matches) > 1:
        raise ValueError(f"Conflicting installed releases for {route}. Select a single dependency package folder.")
    if not matches:
        raise ValueError(f"No usable cooked dependency for {route}. " + "\n".join(errors))
    return next(iter(matches.values()))


class DependencyResolver:
    """Source imports and bundled content are authoritative. Explicit packages beat caches."""
    def __init__(self, project, receipt, job=None, dependency_roots=()):
        self.project = Path(project)
        self.index = dependency_sources(project)
        self.receipt = receipt
        self.job = job
        self.explicit = binary_dependency_index(dependency_roots)
        self.cached = None
        self.used = set()
        if job and job.get("CookRoot"):
            path = Path(job["CookRoot"]) / "result.json"
            if path.is_file():
                self.used = {(self.project / key).resolve() for key in read(path).get("UsedProviderAssets", {})}

    def find(self, identity, version, route, *, preview=False, admission=False):
        sources = self.index[0].get(identity, [])
        direct = any(bundled or any(asset.is_relative_to(path.parent.resolve()) for asset in self.used)
                     for path, _, bundled in sources)
        choices = self.explicit.get(identity)
        if sources and (direct or not choices):
            path, data, bundled = dependency_candidate(self.index, identity, route)
            if not preview or "release" in data:
                path, data, bundled = resolve_dependency(self.index, identity, version, route)
            return path, data, "bundled" if bundled else "source"
        if not choices:
            if self.cached is None:
                saved = self.project / "Saved"
                self.cached = binary_dependency_index([saved / "AtlasAuthoring/Dependencies", saved / "Atlas/Installed"])
            choices = self.cached.get(identity)
        if not choices:
            dependency_candidate(self.index, identity, route)  # Detailed missing/unreadable manifest error.
        if not self.receipt:
            raise ValueError(f"{route}: cook this mod to check the selected binary's platform and base.")
        directory, data = binary_dependency(choices, version, route, self.receipt, self.job if admission else None)
        return directory / "ams_manifest.json", data, "selected package" if identity in self.explicit else "installed package"


def test_packages(project, root, *, dependency_roots=(), job=None, admission=True):
    """Resolve and verify all local providers before starting the native installation."""
    project, root = Path(project), Path(root)
    manifest = read(root / "ams_manifest.json")
    if not manifest["package"].get("dependencies"):
        return [root]
    cooker = runpy.run_path(str(Path(__file__).with_name("CookContentMod.py")))
    receipt = read(root / "ams_cooked.json")
    resolver = DependencyResolver(project, receipt, job, dependency_roots)
    result, visited = [], set()
    selected_binaries = {}
    def visit(package, data, chain, manifest_path):
        key = data["contentId"].casefold()
        try:
            requirements = cooker["dependency_specs"](data["package"])
        except ValueError as error:
            raise ValueError(f"{' -> '.join((*chain, key))} ({manifest_path}): {error}") from error
        for identity, version in requirements.items():
            route = " -> ".join((*chain, key, identity))
            if identity in (*chain, key):
                raise ValueError("Content dependency cycle: " + route)
            if identity in selected_binaries:
                actual = selected_binaries[identity]
                if version and version != actual:
                    raise ValueError(f"{route} requires version {version}; another dependency selected {actual}.")
                continue
            path, provider, kind = resolver.find(identity, version, route, admission=admission)
            if kind not in ("source", "bundled"):
                visit(path.parent, provider, (*chain, key), path)
                selected_binaries[identity] = provider["release"]["version"]
                continue
            if identity in visited:
                continue
            if kind == "bundled":
                visit(None, provider, (*chain, key), path)
                continue
            try:
                cooked, _ = cooker["checked_provider"](project / "KLETKA_ModKit.uproject", path.parent,
                    provider["package"]["pluginName"], receipt["Platform"], receipt["BaseRegistrySha256"], version)
            except (OSError, ValueError, TypeError, KeyError) as error:
                raise ValueError(f"Cannot use dependency {route} ({path}): {error}") from error
            visit(cooked, read(cooked / "ams_manifest.json"), (*chain, key), path)
        visited.add(key)
        if package is not None:
            result.append(package)
    visit(root, manifest, (), root / "ams_manifest.json")
    return result


def selection_root(project, manifest, job):
    identity = [manifest["contentId"], manifest["release"]["version"], job["SourceFingerprint"]]
    key = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    return Path(project) / "Saved/AtlasAuthoring/ReleaseSelections" / key


def select_release(path, *, first=False, exclude=False, completed_job=None):
    """Pin one desktop artifact per source revision. Never promote a recook implicitly."""
    path = Path(path).resolve(strict=True)
    job = (completed_job or read_job(path)) if first or exclude else check_ready(path)
    project = Path(job["Project"]).resolve()
    platform = job["TargetPlatform"]
    if platform not in ("Win64", "Linux") or path.parent.parent != project / "Saved/AtlasAuthoring/Builds":
        raise ValueError("Select a local desktop cook.")
    package = path.parent / "Cook/Package"
    manifest = read(package / "ams_manifest.json")
    folder = selection_root(project, manifest, job)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / (platform + ".json")
    with file_lock(folder / "selection.lock"):
        if first and target.exists():
            return "Existing selection retained."
        if exclude:
            write(target, {"Excluded": True})
            return f"{platform} removed from this release. The cook is still in Saved/AtlasAuthoring/Builds."
        if job.get("ReceivingGameCheck", {}).get("Admitted") is not True:
            raise ValueError("A successful package admission check is required to select this build.")
        pin = digest(package / "ams_cooked.json")
        report = read(package.parent / "result.json")
        if not report.get("Success") or report.get("CookedReceiptSha256") != pin:
            raise ValueError("Stale cook report. Rebuild Mod.")
        if not first:
            publish = runpy.run_path(str(Path(__file__).with_name("PublishContentMod.py")))
            _, receipt, _ = publish["validate_package"](package)
            if receipt["Platform"] != platform:
                raise ValueError("The package does not match the selected platform.")
            publish["check_published_pins"](project, manifest, {platform: pin})
        write(target, {"Build": path.parent.name, "Receipt": pin})
    return f"Selected {platform} build {path.parent.name} ({pin[:12]})."


def release_jobs(project, manifest, job, platform, own_pin):
    attempts = project / "Saved/AtlasAuthoring"
    for path in sorted((attempts / "ReleaseTargets").glob("*/job.json")):
        yield path, None
    builds = attempts / "Builds"
    for target in ("Win64", "Linux"):
        file = selection_root(project, manifest, job) / (target + ".json")
        if not file.exists():
            continue
        selected = read(file)
        if selected.get("Excluded") is True:
            if target == platform:
                raise ValueError(f"{target} is excluded. Choose Use Current Build before exporting.")
            continue
        path = (builds / selected["Build"] / "job.json").resolve()
        if path.parent.parent != builds.resolve() or not path.is_file():
            raise ValueError(f"Selected {target} build is missing. Rebuild and choose Use Current Build.")
        if target == platform:
            if selected["Receipt"] != own_pin:
                raise ValueError(f"A different {target} build is selected. Choose Use Current Build or increase the mod version.")
            continue
        yield path, (target, selected["Receipt"])


def release_artifact_hashes(job, manifest, receipt):
    """Advertise other verified builds without declaring their payloads installed."""
    project = Path(job["Project"])
    if project.suffix == ".uproject":
        project = project.parent
    contract = manifest["package"].get("compatibilityHash")
    source_files = job.get("SourceFingerprint")
    if not contract or not source_files:
        return {}
    platform = receipt["Platform"]
    pins = {platform: digest(Path(job["Package"]) / "ams_cooked.json")}
    validate = None
    for path, selection in release_jobs(project, manifest, job, platform, pins[platform]):
        try:
            other = read(path)
        except (OSError, ValueError):
            if selection:
                raise
            continue
        if selection and (other.get("SourceFingerprint") != source_files or other.get("TargetPlatform") != selection[0]
                          or other.get("ReceivingGameCheck", {}).get("Admitted") is not True
                          or other.get("Status") not in ("cooked", "installed", "launched-unverified")):
            raise ValueError(f"Selected {selection[0]} build no longer valid: {path}")
        if (not isinstance(other, dict) or other.get("SourceFingerprint") != source_files
                or other.get("TargetPlatform") in (platform, None)
                or other.get("Status") not in ("cooked", "installed", "launched-unverified", "Ready")
                or other.get("ReceivingGameCheck", {}).get("Admitted") is False):
            continue
        target = other["TargetPlatform"]
        if target == "Linux" and other.get("ReceivingGameCheck", {}).get("Admitted") is not True:
            continue
        package = (path.parent / "Cook/Package").resolve(strict=True)
        if not package.is_relative_to(path.parent.resolve()):
            raise ValueError(f"Release target package escapes the build directory: {path}")
        report = read(package.parent / "result.json")
        pin = digest(package / "ams_cooked.json")
        if selection and pin != selection[1]:
            raise ValueError(f"Selected {target} receipt changed: {path}")
        if not report.get("Success") or report.get("CookedReceiptSha256") != pin:
            raise ValueError(f"Stale {target} cook report in {path.parent}.")
        if other.get("StudioCook"):
            admission = path.parent / "receiving-game.json"
            checked = read(admission)
            if (other.get("ReceivingGameCheckSha256") != digest(admission)
                    or other.get("ReceivingGameCheck") != checked or other.get("CookReceiptSha256") != pin
                    or checked.get("Admitted") is not True or checked.get("Stage") != "PackageValidated"
                    or checked.get("CookReceiptSha256") != pin or checked.get("Platform") != target
                    or checked.get("ContentId") != manifest["contentId"]):
                raise ValueError(f"Missing studio admission evidence for {target} in {path.parent}.")
        if validate is None:
            validate = runpy.run_path(str(Path(__file__).with_name("PublishContentMod.py")))["validate_package"]
        if other.get("StudioCook"):
            candidate, cooked, files = validate(package, studio_platform=target)
        else:
            candidate, cooked, files = validate(package)
        if selection:
            verify_cook_inputs(dict(other, CookRoot=str(package.parent)), project, cooked)
        if (candidate["contentId"] != manifest["contentId"] or candidate["release"]["version"] != manifest["release"]["version"]
                or candidate["package"].get("compatibilityHash") != contract or cooked["Platform"] != target):
            raise ValueError(f"Different release identity or network contract in {path}.")
        if target in pins and pins[target] != files["ams_cooked.json"]:
            raise ValueError(f"Different {target} packages for the same source and version. Keep one release target or increment the mod version.")
        pins[target] = files["ams_cooked.json"]
    return pins if len(pins) > 1 else {}


def release_summary(project, manifest, receipt=None, job=None, *, dependency_roots=(), verified=None, published=None):
    """Player-facing consequences and evidence for this artifact only."""
    package = manifest["package"]
    network = package.get("network", {})
    limits = package.get("compatibility", {})
    dependencies = package.get("dependencies", [])
    required = {content_id: "type unknown" for content_id in dependencies}
    if required:
        resolver = DependencyResolver(project, receipt, job, dependency_roots)
        for spec in required:
            identity, _, version = spec.partition("@")
            try:
                path, data, kind = resolver.find(identity.strip().casefold(), version.strip(), spec, preview=True)
                policy = data["package"]
                detail = f"{kind}, version {data.get('release', {}).get('version', 'unknown')}, {path.parent}"
                if kind.endswith("package"):
                    detail += f", {receipt['Platform']}, SHA256 {digest(path.with_name('ams_cooked.json'))}"
                required[spec] = "{} ({}) — {}".format(policy.get("entitlementType", "type unknown"),
                    policy.get("joinEntitlementPolicy", "ownership unknown"), detail)
            except (OSError, KeyError, TypeError, ValueError) as error:
                required[spec] = f"type unknown ({error})"
    receipt = receipt or {}
    target = receipt.get("Platform")
    base_warning = (job or {}).get("BaseWarning", "")
    artifacts = package.get("artifacts", {})
    platforms = sorted({"Win64", "Linux", "PS4", "PS5", "XB1", "XSX", "Switch"} | set(artifacts) | ({target} if target else set()))
    mode = ("dependency fingerprints checked at load" if "RequiredPackages" in receipt
            and "ExactCatalogSha256" not in receipt else "exact base required")
    listed = lambda values: ", ".join(values) or "none"
    admission = (job or {}).get("ReceivingGameCheck", {})
    receiving = ("Package checks passed. Runtime mounting and equipping require a playtest."
                 if admission.get("Admitted") is True else
                 f"{admission.get('Stage', 'Validation')}: {admission.get('Reason')}" if admission else "Not checked.")
    scope = package.get("multiplayerScope", "unspecified")
    cosmetic = (package.get("contentClass") == "CreatorContent" and scope == "PublicCosmetic"
                and network.get("bCosmeticOnly") and not network.get("bServerRequired") and not network.get("bClientRequired"))
    public = ("blocked by " + scope if scope in ("OfflineOnly", "PrivateOnly") else
              "allowed by public-safe flag" if network.get("bPublicSafe") else
              "allowed as optional cosmetics" if cosmetic else "blocked: bPublicSafe=false")
    settings = Path(project) / "Config/ModKitPublishing.json"
    workshop_tags = "Workshop catalog unavailable"
    if settings.is_file():
        catalog = read(settings).get("SteamWorkshop", {}).get("CatalogTags", [])
        select = runpy.run_path(str(Path(__file__).with_name("SteamWorkshopMetadata.py")))["tag_selection"]
        chosen, skipped = select([t.strip() for t in manifest.get("profile", {}).get("card", {}).get("tags", [])], catalog)
        workshop_tags = (listed(sorted(chosen)) if chosen else "WARNING: no matching catalog tags") + "; ignored: " + listed(skipped)
    verified, published = verified or {}, published or {}
    return {
        "Platforms": listed(f"{p} ({'cooked' if p == target else 'verified sibling' if p in verified else 'declared only' if p in artifacts else 'no artifact'})"
                            for p in platforms),
        "Verified release targets": listed(f"{key} ({pin[:12]})" for key, pin in sorted(verified.items())),
        "Published (local store receipts)": listed(f"{key} ({pin[:12]})" for key, pin in sorted(published.items())),
        "Local use": "check package and dependencies in game",
        "Public host (manifest)": public,
        "Crossplay (manifest)": "declared safe; platform rules still apply" if network.get("bCrossplaySafe") else "not marked crossplay-safe",
        "Workshop tags": workshop_tags,
        "Cook compatibility": (f"{receipt.get('BaseRelease')} / {mode}" + (f" | {base_warning}" if base_warning else "")) if receipt else "pending cook",
        "Selected game admission": receiving,
        "Game build limits": "{} to {}; branches: {}".format(limits.get("minGameBuild") or "unbounded",
            limits.get("maxGameBuild") or "unbounded", listed(limits.get("supportedBranches", [])) if limits.get("supportedBranches") else "any"),
        "Runtime format": package.get("runtimeFormat", "unspecified"),
        "Required content / DLC": listed(f"{k}: {v}" for k, v in sorted(required.items())),
        "Conflicts": listed(package.get("conflicts", [])),
        "Multiplayer": "{}; required on server: {}; required on client: {}; crossplay-safe declaration: {}".format(
            package.get("multiplayerScope", "unspecified"), network.get("bServerRequired", False),
            network.get("bClientRequired", False), network.get("bCrossplaySafe", False)),
        "Saves / progression": "Test reload with this content present and missing. The active game session sets achievement policy.",
        "Private gameplay test": (job or {}).get("AuthorPlaytest", {}).get("Verdict", "unverified"),
    }


def record_playtest(path, passed):
    job = check_ready(path, local_test=True)
    if job["Status"] != "launched-unverified" or not job.get("LastLaunch"):
        raise ValueError("Launch this cook's isolated test copy before recording a result.")
    launch_path = Path(job["LastLaunch"])
    if not launch_path.is_file() or not launch_path.resolve().is_relative_to(Path(path).resolve().parent):
        raise ValueError("Launch evidence unavailable. Launch the test copy again.")
    previous = read(launch_path)
    if previous.get("Status") != "launched-unverified":
        raise ValueError("Invalid launch evidence. Launch the test copy again.")
    job["AuthorPlaytest"] = {"Verdict": "author reported pass" if passed else "author reported failure",
                             "ReceiptSha256": digest(Path(job["Package"]) / "ams_cooked.json"),
                             "Launch": str(launch_path)}
    write(path, job)
    return job["AuthorPlaytest"]["Verdict"]


def current_job(project, plugin, *, required=True, linux_receipt="", executable=""):
    root = Path(project).resolve() / "Saved/AtlasAuthoring/Builds"
    plugin = Path(plugin).resolve()
    candidates = []
    for path in root.glob("*/job.json"):
        try:
            data = read(path)
        except (ValueError, OSError):
            # start() names attempts <plugin>-<uuid>. Retain a broken current
            # attempt for diagnostics without blocking other features' cooks.
            if path.parent.name.rpartition("-")[0] == plugin.stem:
                candidates.append(path)
            continue
        if executable and not linux_receipt and isinstance(data, dict) and Path(data.get("GameExecutable", "")).resolve() != Path(executable).resolve():
            continue
        if isinstance(data, dict) and isinstance(data.get("Plugin"), str) and Path(data["Plugin"]).resolve() == plugin:
            if data.get("TargetPlatform", "Win64") == ("Linux" if linux_receipt else "Win64"):
                if not linux_receipt or data.get("BaseRelease") == Path(linux_receipt).parent.name:
                    candidates.append(path)
    if not candidates:
        if required:
            raise ValueError("No build exists for this feature. Save it and choose Cook Mod first.")
        return None
    return max(candidates, key=lambda p: p.stat().st_mtime_ns)


def playtest_command(job, user):
    """Configure the selected Windows Shipping game in this launch's fresh user directory."""
    installed = Path(job["InstalledRoot"]).resolve(strict=True)
    state = user / "Saved/AdvancedModdingSystem"
    config = user / "Saved/Config/Windows/Game.ini"
    config.parent.mkdir(parents=True, exist_ok=True)
    # Client Shipping builds do not apply -ini:Game command-line overrides.
    with config.open("x", encoding="utf-8-sig") as settings:
        settings.write("[/Script/AtlasModdingSystemRuntime.AtlasModdingDeveloperSettings]\n")
        settings.write(f'InstalledContentRoot=(Path="{installed.as_posix()}")\n')
        settings.write(f'UserStateRoot=(Path="{state.as_posix()}")\n')
    return [job["GameBinary"], "-windowed", "-ResX=1280", "-ResY=720", "-nosplash", "-log",
            "-SaveToUserDir", "-UserDir=" + user.as_posix() + "/", "-abslog=" + str(user / "game.log")]


def installed_fingerprint(root):
    root = Path(root).resolve(strict=True)
    result = {}
    for entry in root.rglob("*"):
        if entry.is_file():
            if not entry.resolve().is_relative_to(root):
                raise ValueError("Installed test copy contains a link outside its directory: " + str(entry))
            result[entry.relative_to(root).as_posix()] = digest(entry)
    if not result: raise ValueError("Installed test copy is empty; install it again.")
    return result


def check_ready(path, *, local_test=False, archived=False):
    job = read_job(path)
    if job["Status"] not in ("cooked", "installed", "launched-unverified"):
        raise ValueError(job.get("Error", "Build is " + job["Status"] + "; open " + str(path)))
    if not sources_match(job):
        raise ValueError("Saved mod sources changed since cooking; build them again.")
    if not job.get("Package"):
        raise ValueError("This build record has no cooked package to verify. Cook the mod first.")
    package = Path(job["Package"])
    manifest = read(package / "ams_manifest.json")
    receipt = package / "ams_cooked.json"
    record = read(receipt)
    if not archived:
        verify_cook_inputs(job, job["Project"], record)
    platform = record["Platform"]
    if platform != job.get("TargetPlatform", "Win64") or digest(receipt) != manifest["package"]["artifacts"][platform]["hashSha256"]:
        raise ValueError("Cooked receipt differs from the manifest.")
    for entry in record["Files"]:
        source = (package / entry["Path"]).resolve(strict=True)
        if not source.is_relative_to(package.resolve()) or digest(source) != entry["Sha256"]:
            raise ValueError("Cooked package changed: " + str(source))
    if platform == "Linux" and job.get("ReceivingGameCheck", {}).get("Admitted") is not True:
        admission = job.get("ReceivingGameCheck", {})
        raise ValueError(f"{admission.get('Stage', 'Linux admission')}: {admission.get('Reason') or 'Linux base compatibility has not been verified.'}")
    if platform == "Win64":
        executable = Path(job["GameExecutable"]).resolve(strict=True)
        binary = game_binary(executable)
        containers = game_content_files(executable)
        cache = game_file_hashes([*containers, executable, binary], job.get("GameFileHashCache") if local_test else None)
        game_files = {str(p): cache[str(p)]["Sha256"] for p in containers}
        executable_hash, binary_hash = cache[str(executable)]["Sha256"], cache[str(binary)]["Sha256"]
        signature = game_catalog_fingerprint(binary)
        registry = Path(job["GameRegistry"])
        changed = (executable_hash != job["GameExecutableSha256"] or str(binary) != job.get("GameBinary")
                   or binary_hash != job.get("GameBinarySha256") or game_files != job.get("GameContentFingerprint")
                   or signature != job.get("GameCatalogFingerprint", {}) or not registry.is_file()
                   or digest(registry) != job["GameRegistrySha256"])
        cache_changed = cache != job.get("GameFileHashCache")
        job["GameFileHashCache"] = cache
        if changed:
            registry = game_registry(job["GameExecutable"], job["Project"], Path(job["Engine"]) / "Engine")
            job.update(GameExecutableSha256=executable_hash, GameRegistry=str(registry),
                       GameRegistrySha256=digest(registry), GameBinary=str(binary), GameBinarySha256=binary_hash,
                       GameContentFingerprint=game_files, GameCatalogFingerprint=signature)
            job["ReceivingGameCheck"] = check_receiving_game(job, Path(job["Project"]) / "KLETKA_ModKit.uproject",
                Path(path).parent / ("ReceivingGame-" + uuid.uuid4().hex))
            job.pop("LastLaunch", None)
            job.pop("AuthorPlaytest", None)
            if job["Status"] == "launched-unverified":
                job["Status"] = "installed"
            if job["ReceivingGameCheck"].get("Admitted") is None:
                raise ValueError("Could not verify the updated game: " + job["ReceivingGameCheck"]["Reason"])
        if changed or cache_changed:
            write(path, job)
    admission = job.get("ReceivingGameCheck", {})
    if admission.get("Admitted") is False:
        raise ValueError(f"{admission.get('Stage', 'Admission')}: {admission.get('Reason', 'The selected game rejected the package.')}")
    if job["Status"] in ("installed", "launched-unverified"):
        for member, recorded in job.get("InstalledDependencyFingerprints", {}).items():
            if installed_fingerprint(member) != recorded:
                raise ValueError("Installed dependency changed: " + member)
        if installed_fingerprint(job["InstalledModRoot"]) != job.get("InstalledFingerprint"):
            raise ValueError("Installed test copy changed. Cook and install a new test copy before launching.")
    return job


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--job", required=True, type=Path)
    sys.exit(0 if worker(parser.parse_args().job) else 1)
