# Copyright Callback LLP. All Rights Reserved.
"""Read-only diagnostics for saved authoring files and the selected local cook."""
from pathlib import Path
import re
import runpy


def _tool(filename):
    return runpy.run_path(str(Path(__file__).with_name(filename + ".py")))


workflow = _tool("ContentModWorkflow")
cooker = _tool("CookContentMod")
playtest = _tool("PlaytestTools")
source = _tool("ExportContentModSource")
read = workflow["read"]
digest = workflow["digest"]
INPUT_ERRORS = (ValueError, KeyError, TypeError, AttributeError, IndexError, OSError, RuntimeError)


def _public(detail):
    """Keep local paths and URL parameters out of text copied to support."""
    if isinstance(detail, KeyError):
        detail = f"Missing required field {detail}."
    text = re.sub(r"(?i)https?://\S+", "[link]", str(detail))
    text = re.sub(r"(?i)([\\/](?:users|home)[\\/])[^\\/:?\r\n\x22<>|]+", r"\1[user]", text)
    text = re.sub(r"(?i)(?:[a-z]:[\\/]|\\\\|/(?:users|home|tmp|private)/)(?:[^\\/:?\r\n\x22<>|]*[\\/])*", "[...]/", text)
    return " ".join(text.split())[:600]


def _source(project, plugin, platform, native_check, add):
    folder = plugin if plugin.is_dir() else plugin.parent
    if not folder.is_relative_to(project / "Plugins/GameFeatures"):
        raise ValueError("Choose a mod under Plugins/GameFeatures in this ModKit.")
    manifest_path = folder / "ams_manifest.json"
    manifest = read(manifest_path)
    name = manifest["package"]["pluginName"]
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", name):
        raise ValueError("Invalid pluginName in ams_manifest.json.")
    descriptor = folder / (name + ".uplugin")
    if plugin not in (folder, descriptor):
        raise ValueError(f"Manifest expects {descriptor.name}, selected {plugin.name}.")
    if descriptor.is_symlink() or manifest_path.is_symlink():
        raise ValueError("The manifest and descriptor must be local files.")
    source["validate_identity"](name, read(descriptor), manifest)
    if not re.fullmatch(r"[a-zA-Z0-9_.-]+", manifest["contentId"]):
        raise ValueError("Invalid contentId in ams_manifest.json.")
    cooker["target_artifact"](manifest, platform)
    if native_check:
        result = native_check(str(manifest_path))
        if not result or not result.valid:
            reasons = [f"{m.message} {getattr(m, 'suggested_fix', '')}" for m in result.messages] if result else []
            raise ValueError(" ".join(reasons) or "The editor rejected ams_manifest.json.")
        for item in result.messages:
            if "WARNING" in str(item.severity).upper():
                add("Manifest", "warning", item.message, item.suggested_fix)
    return descriptor, manifest


def _dependencies(project, manifest, roots, job):
    """Use the cooker's version grammar and the local test resolver without invoking a game."""
    direct = cooker["dependency_specs"](manifest["package"])
    if not direct:
        return "No declared dependencies."
    if job:
        packages = workflow["test_packages"](project, job["Package"], dependency_roots=roots, job=job, admission=False)
        return f"{len(packages) - 1} separate test package(s). Required: " + ", ".join(manifest["package"]["dependencies"])
    # There is no receipt or test package yet. Resolve source and bundled manifests.
    resolver = workflow["DependencyResolver"](project, None, dependency_roots=roots)
    found = {}

    def visit(requirements, chain):
        for identity, version in requirements.items():
            route = " -> ".join((*chain, identity))
            if identity in chain:
                raise ValueError("Dependency cycle: " + route)
            _, provider, kind = resolver.find(identity, version, route)
            if identity in found:
                continue
            found[identity] = f"{identity} {provider['release']['version']} ({kind})"
            visit(cooker["dependency_specs"](provider["package"]), (*chain, identity))

    visit(direct, (manifest["contentId"].casefold(),))
    return ", ".join(found.values())


def _build(project, descriptor, manifest, executable, linux_receipt, add):
    # read_job, check_ready and test_packages(admission=True) can acquire locks,
    # refresh a registry, invalidate a launch or run an editor. Never do that here.
    path = workflow["current_job"](project, descriptor, required=False, executable=executable, linux_receipt=linux_receipt)
    if not path:
        add("Cook", "unverified", "No build for this selection.", "Choose Cook Mod after saving changes.")
        return
    path = path.resolve(strict=True)
    if not path.is_relative_to(project / "Saved/AtlasAuthoring/Builds"):
        raise ValueError("Build record outside this ModKit.")
    job = read(path)
    if Path(job["Project"]).resolve() != project or Path(job["Plugin"]).resolve() != descriptor:
        raise ValueError("The build belongs to a different project or mod.")
    if job["Status"] in ("starting", "cooking"):
        add("Cook", "unverified", "Build in progress.", "Wait for the cook to finish.")
        return
    if "SourceFingerprint" in job and not workflow["sources_match"](job):
        add("Cook", "warning", "Saved sources changed since the last build.", "Rebuild Mod before testing.")
        return
    if job["Status"] == "failed":
        raise ValueError(job.get("Error") or "Cook failed. See worker.log.")
    if job["Status"] not in ("cooked", "installed", "launched-unverified") or "SourceFingerprint" not in job:
        add("Cook", "unverified", "No completed cook with source fingerprints.", "Rebuild Mod.")
        return
    package = Path(job["Package"]).resolve(strict=True)
    if (package != path.parent / "Cook/Package" or Path(job["CookRoot"]).resolve() != package.parent):
        raise ValueError("This package is outside its cook attempt.")
    cooked, receipt, files = _tool("PublishContentMod")["validate_package"](package)
    if (cooked["contentId"] != manifest["contentId"] or cooked["release"]["version"] != manifest["release"]["version"]
            or cooked["package"]["pluginName"] != descriptor.stem or receipt["Platform"] != job["TargetPlatform"]):
        raise ValueError("Cooked identity, version or platform differs from the selected mod.")
    if cooker["dependency_specs"](cooked["package"]) != cooker["dependency_specs"](manifest["package"]):
        raise ValueError("Cooked dependencies differ from the selected mod.")
    record = package.parent / "result.json"
    if not record.is_file():
        add("Cook", "unverified", "No result.json for this package.", "Choose Rebuild Mod to record a fresh result.")
        return
    result = read(record)
    if not result.get("Success") or result.get("CookedReceiptSha256") != files["ams_cooked.json"]:
        raise ValueError("The package does not match this cook's result.json.")
    workflow["verify_cook_inputs"](job, project, receipt)
    add("Cook", "ok", f"{receipt['Platform']} package and {len(receipt['Files'])} payload files verified.")
    return path, job, receipt, files["ams_cooked.json"]


def _compatibility(project, build, executable, linux_receipt, add):
    job = build[1] if build else None
    if linux_receipt:
        _, _, registry_hash, _ = workflow["linux_base"](project, linux_receipt)
        changed = job and registry_hash != job["GameRegistrySha256"]
    elif executable:
        exe = Path(executable).resolve(strict=True)
        if not exe.is_file() or exe.suffix.lower() != ".exe":
            raise ValueError("Choose the installed game's Windows executable.")
        binary = workflow["game_binary"](exe)
        if job:
            containers = workflow["game_content_files"](exe)
            hashes = workflow["game_file_hashes"]([*containers, exe, binary], job.get("GameFileHashCache"))
            changed = (hashes[str(exe)]["Sha256"] != job["GameExecutableSha256"]
                       or hashes[str(binary)]["Sha256"] != job["GameBinarySha256"]
                       or str(binary) != job["GameBinary"]
                       or {str(p): hashes[str(p)]["Sha256"] for p in containers} != job["GameContentFingerprint"]
                       or workflow["game_catalog_fingerprint"](binary) != job.get("GameCatalogFingerprint", {})
                       or digest(job["GameRegistry"]) != job["GameRegistrySha256"])
    else:
        add("Compatibility", "unverified", "No target selected.", "Choose the game executable or a Linux cooking base.")
        return False
    if not job:
        add("Compatibility", "unverified", "No current package to check against the selected game.")
        return False
    if changed:
        add("Compatibility", "warning", "Game files changed since the recorded check.", "Run Test in Game again or rebuild.")
        return False
    result = job.get("ReceivingGameCheck", {})
    _, _, receipt, pin = build
    if result.get("CookReceiptSha256") and result["CookReceiptSha256"].lower() != pin:
        add("Compatibility", "unverified", "The admission record belongs to a different cook.", "Rebuild Mod.")
        return False
    if result.get("Admitted") is True:
        if (result.get("Stage") != "PackageValidated" or result.get("ContentId") != receipt["ContentId"]
                or result.get("Platform") != receipt["Platform"] or not result.get("CookReceiptSha256")):
            add("Compatibility", "unverified", "The admission record cannot be tied to this package.", "Rebuild Mod.")
            return False
        add("Compatibility", "ok", "The selected game accepted this package.")
        return True
    status = "fail" if result.get("Admitted") is False else "unverified"
    add("Compatibility", status, f"{result.get('Stage', 'Admission')} — {result.get('Reason') or 'No result recorded.'}",
        "Check the selected game and rebuild with its matching ModKit.")
    return False


def _play(path, job, pin, identity, add):
    if not job.get("InstalledModRoot"):
        add("Install", "unverified", "No isolated test copy.", "Choose Test in Game.")
        return
    root = Path(job["InstalledRoot"]).resolve(strict=True)
    if root.parent != path.parent or not root.name.startswith("TestInstall-"):
        raise ValueError("Unknown test installation. Start a fresh playtest.")
    main = Path(job["InstalledModRoot"]).resolve(strict=True)
    for member, expected in [(main, job["InstalledFingerprint"]), *job.get("InstalledDependencyFingerprints", {}).items()]:
        directory = Path(member).resolve(strict=True)
        if not directory.is_relative_to(root) or workflow["installed_fingerprint"](directory) != expected:
            raise ValueError(f"Test copy changed: {directory.name}.")
    if digest(main / "ams_cooked.json") != pin:
        raise ValueError("The isolated test copy belongs to a different cook.")
    add("Install", "ok", "Isolated test copy matches this cook.")
    if not job.get("LastLaunch"):
        add("Activation", "unverified", "No launch recorded.", "Choose Test in Game.")
        return
    host = playtest["local_launch"](workflow, path, job)
    for player in [host] + ([host["Guest"]] if host.get("Guest") else []):
        role = player["Role"]
        row = next((m for m in player["Profile"]["Mods"] if playtest["key"](m) == identity.casefold()), None)
        omitted = player is host.get("Guest") and identity.casefold() in {
            key.casefold() for key in player.get("Omitted", [])}
        if not omitted and (not row or row.get("Receipts", {}).get("Win64") != pin):
            raise ValueError(f"{role} profile does not match this cook.")
        observed = playtest["player_report"](player)
        if player is host.get("Guest"):
            scenario = player.get("Scenario", "Pair")
            failure = player.get("Error") or observed.get("NetworkFailure")
            if failure:
                status = "warning" if scenario == "MissingDependency" else "fail"
                add("Join", status, f"{scenario} — {failure}", "Inspect the guest log and retry with matching packages.")
            elif observed.get("ClientExperience"):
                add("Join", "ok", f"{scenario} — guest reached the network game.")
            elif observed.get("LobbyJoined"):
                add("Join", "unverified", f"{scenario} — lobby joined. Travel to gameplay is unconfirmed.")
            else:
                add("Join", "unverified", f"{scenario} — no guest gameplay recorded.", "Join the host and enter the game.")
        if omitted:
            add("Activation", "info", f"{role} intentionally omitted {identity}.")
            continue
        event = next(m for m in observed["Content"] if playtest["key"](m) == identity.casefold())
        failure = event.get("FirstFailure") or player.get("Error")
        if failure and player.get("Omitted") and player.get("Scenario") == "MissingDependency":
            add("Activation", "warning", f"{role} omitted a required dependency for this test — {failure}",
                "Test with all dependencies to check normal play.")
        elif failure:
            add("Activation", "fail", f"{role} — {failure}", "Inspect the failed stage in Test Report and retest.")
        elif event.get("Activation") == "Active":
            add("Activation", "ok", f"{role} activated the Game Feature.")
        elif event.get("Activation") == "OptionalSkipped":
            add("Activation", "warning", f"{role} skipped optional content.", "Check active content for this session.")
        else:
            last = event.get("Activation") or event.get("LastSuccess") or "no events"
            add("Activation", "unverified", f"{role} — {last}.", "Reach the activation point and check Test Report.")
    verdict = job.get("AuthorPlaytest", {})
    if verdict.get("ReceiptSha256") == pin and verdict.get("Launch") == job["LastLaunch"]:
        if verdict.get("Verdict") == "author reported pass":
            add("In game", "ok", "The author reported a pass for this launch.")
            return
        if verdict.get("Verdict") == "author reported failure":
            add("In game", "fail", "The author reported a failure for this launch.", "Fix the observed behavior and retest.")
            return
    add("In game", "unverified", "Activation alone cannot confirm the effect.", "Check the result in game and record it.")


def diagnose(project, plugin, *, executable="", linux_receipt="", dependency_roots=(), native_check=None):
    """Only summary/checks are for display. package and job_path are private, local paths."""
    checks = []
    report = dict(checks=checks, content_id="", package="", job_path="")

    def add(stage, status, message, action=""):
        checks.append(dict(stage=stage, status=status, message=_public(message), action=_public(action)))

    def finish():
        report["status"] = next(s for s in ("fail", "warning", "unverified", "ok") if any(c["status"] == s for c in checks))
        report["summary"] = "\n".join(f"[{c['status'].upper()}] {c['stage']} — {c['message']} {c['action']}".rstrip() for c in checks)
        return report

    try:
        project = Path(project).resolve(strict=True)
        descriptor, manifest = _source(project, Path(plugin).resolve(strict=True),
                                       "Linux" if linux_receipt else "Win64", native_check, add)
        report["content_id"] = manifest["contentId"]
        add("Manifest", "ok", f"{manifest['contentId']} {manifest['release']['version']} — {descriptor.name}")
    except INPUT_ERRORS as error:
        add("Manifest", "fail", error, "Review ams_manifest.json and the .uplugin, then validate the feature.")
        return finish()
    build = job = None
    stage = "Files"
    try:
        if not any(p.is_file() for p in (descriptor.parent / "Content").rglob("*.uasset")):
            raise ValueError("No saved Game Feature asset under Content.")
        config = descriptor.parent / "Config"
        for path in config.rglob("*"):
            relative = path.relative_to(descriptor.parent).as_posix()
            if path.is_file() and not source["source_file"](relative, descriptor.stem):
                raise ValueError(f"Unsupported mod configuration: {relative}.")
        add("Files", "ok", "Saved content found.")
        stage = "Cook"
        build = _build(project, descriptor, manifest, executable, linux_receipt, add)
        if build:
            path, job, _, pin = build
            report.update(job_path=str(path), package=job["Package"])
    except INPUT_ERRORS as error:
        add(stage, "fail", error, "Save the mod and rebuild.")
    try:
        add("Dependencies", "ok", _dependencies(project, manifest, dependency_roots, job))
    except INPUT_ERRORS as error:
        pending = "cook this mod to check" in str(error) or "receiving game must verify" in str(error)
        add("Dependencies", "unverified" if pending else "fail", error,
            "Run Test in Game." if pending else "Check required versions and Test Dependency Folder.")
    try:
        admitted = _compatibility(project, build, executable, linux_receipt, add)
    except INPUT_ERRORS as error:
        add("Compatibility", "fail", error, "Check the selected game and rebuild.")
        admitted = False
    if admitted and not linux_receipt:
        try:
            _play(path, job, pin, manifest["contentId"], add)
        except INPUT_ERRORS as error:
            add("Playtest", "warning", error, "Start a new isolated test.")
    else:
        add("In game", "unverified", "No verified launch for this selection.")
    return finish()
