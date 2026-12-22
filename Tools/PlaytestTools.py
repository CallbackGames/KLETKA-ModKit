# Copyright Callback LLP. All Rights Reserved.
"""Local author tests. Profiles contain identities and receipt pins, never install paths."""
import json
import re
import runpy
import shutil
import socket
import subprocess
import time
import uuid
from pathlib import Path

SCENARIOS = {"Single", "Pair", "HostOnly", "MissingDependency", "LateJoin", "Upgrade"}


def package_info(tools, root):
    root = Path(root)
    manifest = tools["read"](root / "ams_manifest.json")
    package = manifest["package"]
    data = root / "ams_cooked.json"
    platform = tools["read"](data)["Platform"]
    references = list(package.get("providerReferences", []))
    hashes = {}
    for key, artifact in package.get("artifacts", {}).items():
        references.extend([artifact, *artifact.get("providerReferences", [])])
        pin = artifact.get("hashSha256", "")
        if re.fullmatch("[a-fA-F0-9]{64}", pin):
            hashes[key] = pin.lower()
    # The received package has one authoritative platform. Other pins are informative.
    hashes[platform] = tools["digest"](data)
    sources = sorted({str(r["provider"]) + "/" + str(r["providerId"]) for r in references
                      if re.fullmatch(r"[a-zA-Z0-9_.-]+", str(r.get("provider", "")))
                      and re.fullmatch("[1-9][0-9]*", str(r.get("providerId", "")))})
    return dict(ContentId=manifest["contentId"], Version=manifest["release"]["version"],
                Platform=platform, Receipts=hashes, Sources=sources or ["Local"],
                Requires=package.get("dependencies", []), Entitlement=package.get("entitlementType", "Unknown"))


def key(row):
    return row["ContentId"].casefold()


def profile(tools, name, packages):
    rows = [package_info(tools, package) for package in packages]
    return dict(Format="AtlasTestProfile/1", Name=name.strip() or rows[-1]["ContentId"],
                Target=rows[-1]["ContentId"], Platform=rows[-1]["Platform"], Mods=rows)


def read_profile(tools, path):
    path = Path(path)
    if path.stat().st_size > 4 * 1024 * 1024:
        raise ValueError("This file is too large for a test profile.")
    plan = tools["read"](path)
    if (not isinstance(plan, dict) or plan.get("Format") != "AtlasTestProfile/1"
            or not isinstance(plan.get("Mods"), list) or not isinstance(plan.get("Target"), str)
            or not isinstance(plan.get("Platform"), str) or not plan["Platform"]):
        raise ValueError("Select a JSON file created with Export Profile.")
    seen = set()
    for row in plan["Mods"]:
        if (not isinstance(row, dict) or not isinstance(row.get("ContentId"), str)
                or not re.fullmatch(r"[a-zA-Z0-9_.-]+", row["ContentId"])
                or key(row) in seen or not isinstance(row.get("Version"), str)
                or row.get("Platform") != plan["Platform"]
                or not isinstance(row.get("Receipts"), dict)
                or not isinstance(row["Receipts"].get(plan["Platform"]), str)
                or not re.fullmatch("[a-f0-9]{64}", row["Receipts"][plan["Platform"]])):
            raise ValueError("Malformed or duplicate package in the profile.")
        seen.add(key(row))
    if not seen or plan["Target"].casefold() not in seen:
        raise ValueError("Missing profile target.")
    return plan


def differences(expected, actual):
    changes = []
    for field in ("Target", "Platform"):
        if expected[field] != actual[field]:
            changes.append(f"{field}: expected {expected[field]}, got {actual[field]}")
    before, after = ({key(m): m for m in plan["Mods"]} for plan in (expected, actual))
    for identity, row in before.items():
        local = after.get(identity)
        if not local:
            changes.append(f"{identity} {row['Version']} missing locally")
        elif row["Version"] != local["Version"]:
            changes.append(f"{identity}: expected {row['Version']}, got {local['Version']}")
        elif row["Receipts"][row["Platform"]] != local["Receipts"][local["Platform"]]:
            changes.append(f"{identity}: same version, different package receipt")
        elif row.get("Requires") != local["Requires"] or row.get("Entitlement") != local["Entitlement"]:
            changes.append(f"{identity}: dependency or entitlement requirements changed")
    changes.extend(f"{i}: additional local package" for i in sorted(after.keys() - before.keys()))
    return changes


def resolve(tools, project, job, request, *, exporting=False, admission=True):
    """Treat an imported set as pins. File locations always come from local options."""
    folder = request.get("test_dependency_folder")
    roots = [project / folder] if folder else []
    root = Path(job["Package"])
    plan = read_profile(tools, project / request["test_profile"]) if request.get("test_profile") and not exporting else None
    packages = tools["test_packages"](project, root, dependency_roots=roots, job=job, admission=admission)
    if plan or (exporting and roots):
        index = tools["binary_dependency_index"](roots)
        local = project / "Saved"
        if plan:
            for identity, candidates in tools["binary_dependency_index"](
                    [local / "AtlasAuthoring/Dependencies", local / "Atlas/Installed"]).items():
                index.setdefault(identity, candidates)
        known = {key(package_info(tools, path)) for path in packages}
        requested = {key(m): m["Version"] for m in plan["Mods"]} if plan else dict.fromkeys(index, "")
        target = tools["read"](root / "ams_cooked.json")
        additions = {}
        for identity in sorted(requested.keys() - known):
            if identity not in index:
                continue
            path, _ = tools["binary_dependency"](index[identity], requested[identity], identity, target, job if admission else None)
            for entry in tools["test_packages"](project, path, dependency_roots=roots, job=job, admission=admission):
                record = package_info(tools, entry)
                i = key(record)
                if i in known:
                    original = next(p for p in packages if key(package_info(tools, p)) == i)
                    if package_info(tools, original) != record:
                        raise ValueError(f"{i}: two different packages selected by this profile.")
                elif i in additions and package_info(tools, additions[i]) != record:
                    raise ValueError(f"{i}: conflicting dependencies in the profile.")
                else:
                    additions[i] = entry
        packages = [*packages[:-1], *additions.values(), root]
    current = profile(tools, request.get("test_profile_name", ""), packages)
    return packages, current, differences(plan, current) if plan else []


def describe(plan):
    lines = [f"{plan['Name']} / {plan['Platform']}"]
    for row in plan["Mods"]:
        lines.append(f"{row['ContentId']} {row['Version']}  {', '.join(row['Sources'])}  "
                     f"{row['Receipts'][row['Platform']][:12]}  rights: {row['Entitlement']}")
        if row["Requires"]:
            lines.append("Requires " + ", ".join(row["Requires"]))
    return "\n".join(lines + ["Local files only. Access to private items and DLC is checked by the store and the game."])


def export_profile(tools, project, current):
    root = project / "Saved/AtlasAuthoring/Profiles"
    root.mkdir(exist_ok=True, parents=True)
    label = re.sub(r"[^\w.-]", "-", current["Name"])[:64]
    path = root / (label + "-" + uuid.uuid4().hex[:12] + ".json")
    tools["write"](path, current)
    return path


def verify_download(tools, job, folder):
    validate = runpy.run_path(str(Path(__file__).with_name("PublishContentMod.py")))["validate_package"]
    validate(folder)
    actual = profile(tools, "", [folder])
    changes = differences(profile(tools, "", [job["Package"]]), actual)
    if changes:
        raise ValueError("Downloaded file differs from this build.\n" + "\n".join(changes))
    return "Downloaded package verified against this cook.\n" + describe(actual)


def upgrade_saves(tools, project, previous, current, user, *, inspect_only=False):
    if not previous:
        raise ValueError("Select launch.json from the earlier isolated test.")
    source = (project / previous).resolve(strict=True)
    builds = (project / "Saved/AtlasAuthoring/Builds").resolve(strict=True)
    if (source.name != "launch.json" or not source.parent.name.startswith("Play-")
            or source.parent.parent.parent != builds):
        raise ValueError("Select an isolated launch.json inside this ModKit's Builds directory.")
    prior = tools["read"](source)
    old = prior.get("Profile")
    if not old:
        # Legacy single-player journals lived under the same immutable cook attempt.
        old = profile(tools, "", [source.parent.parent / "Cook/Package"])
    if old["Target"].casefold() != current["Target"].casefold() or old["Platform"] != current["Platform"]:
        raise ValueError("The previous save belongs to another mod or platform.")
    saved = source.parent / "Saved/SaveGames"
    paths = {}
    for item in saved.rglob("*.sav"):
        if not item.is_file() or item.resolve() != item.absolute():
            raise ValueError("Only ordinary files in the original isolated save folder can be copied.")
        before = tools["digest"](item)
        if not inspect_only:
            destination = user / "Saved/SaveGames" / item.relative_to(saved)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(item, destination)
            if tools["digest"](destination) != before:
                raise ValueError("A save changed while copying. Close the earlier test and try again.")
        paths[item.relative_to(saved).as_posix()] = before
    if not paths:
        raise ValueError("No .sav files found. First play the old version until it saves at a floor stop.")
    return dict(Saves=paths, Changes=differences(old, current), PreviousProfile=old)


def guest_packages(tools, scenario, packages):
    if scenario == "HostOnly":
        policy = tools["read"](Path(packages[-1]) / "ams_manifest.json")["package"].get("network", {})
        if not policy.get("bCosmeticOnly") or policy.get("bClientRequired") or policy.get("bServerRequired"):
            raise ValueError("Host only requires an optional cosmetic mod. Use the same-mod LAN scenario for required content.")
        return packages[:-1], [package_info(tools, packages[-1])["ContentId"]]
    if scenario == "MissingDependency":
        main = tools["read"](Path(packages[-1]) / "ams_manifest.json")
        required = {d.split("@")[0].strip().casefold() for d in main["package"].get("dependencies", [])}
        for path in reversed(packages[:-1]):
            identity = package_info(tools, path)["ContentId"]
            if identity.casefold() in required:
                return [p for p in packages if p != path], [identity]
        raise ValueError("No direct, separately installed dependency to omit. Built-in content cannot be removed.")
    return packages, []


def new_player(tools, job_path, job, scenario, plan, role, installed):
    user = job_path.parent / ("Play-" + uuid.uuid4().hex)
    user.mkdir()
    return dict(Role=role, UserDir=str(user), Log=str(user / "game.log"), Scenario=scenario, Profile=plan,
                InstalledRoot=str(installed), Status="prepared")


def spawn(tools, job, player, headless):
    user = Path(player["UserDir"])
    command = tools["playtest_command"](dict(job, InstalledRoot=player["InstalledRoot"]), user)
    command.append("-AtlasModPlaytest")
    if player["Role"] != "Solo":
        command.extend(["-NoSteam",
                        "-WinX=" + ("650" if player["Role"] == "Guest" else "0")])
        # A local bind uses the same automatic UDP port allocation as the game client.
        # Resource pressure may be temporary. Warn without preventing a launch.
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
                probe.bind(("127.0.0.1", 0))
        except OSError as exc:
            code = getattr(exc, "winerror", None) or exc.errno
            player["LanWarning"] = f"Local UDP port allocation failed ({code}). Check available UDP ports before joining."
    if headless:
        command.extend(["-nullrhi", "-unattended", "-nosound", "-NoSteam"])
    process = subprocess.Popen(command, cwd=Path(command[0]).parent)
    player.update(Status="launched-unverified", Pid=process.pid, Command=command)
    tools["write"](user / "launch.json", player)
    return process


def launch(tools, job_path, job, request, packages, plan, install_guest):
    scenario = request.get("test_scenario", "Single")
    if scenario not in SCENARIOS or job["TargetPlatform"] != "Win64":
        raise ValueError("Select a Windows test scenario.")
    paired = scenario not in ("Single", "Upgrade")
    host = new_player(tools, job_path, job, scenario, plan, "Host" if paired else "Solo", job["InstalledRoot"])
    host["InstalledModRoot"] = job["InstalledModRoot"]
    if scenario == "Upgrade":
        host["Migration"] = upgrade_saves(tools, Path(job["Project"]), request.get("previous_launch"), plan, Path(host["UserDir"]))
    if paired:
        guest, omitted = guest_packages(tools, scenario, packages)
        root = install_guest(guest)
        host["Guest"] = new_player(tools, job_path, job, scenario, dict(plan, Mods=[package_info(tools, p) for p in guest]), "Guest", root)
        host["Guest"]["Omitted"] = omitted
        if scenario == "LateJoin":
            host["Guest"]["Fingerprint"] = tools["installed_fingerprint"](root)
    headless = request.get("headless", False)
    processes = [spawn(tools, job, host, headless)]
    job.update(Status="launched-unverified", LastLaunch=str(Path(host["UserDir"]) / "launch.json"))
    job.pop("AuthorPlaytest", None)
    tools["write"](job_path, job)
    if paired and scenario != "LateJoin":
        try:
            processes.append(spawn(tools, job, host["Guest"], headless))
        except OSError as exc:
            host["Guest"].update(Status="failed", Error=str(exc))
            raise
        finally:
            tools["write"](job["LastLaunch"], host)
    return host, processes


def local_launch(tools, job_path, job):
    path = Path(job["LastLaunch"]).resolve(strict=True)
    if path.parent.parent != job_path.resolve().parent or path.name != "launch.json" or not path.parent.name.startswith("Play-"):
        raise ValueError("Missing or stale launch record.")
    host = tools["read"](path)
    if Path(host["UserDir"]).resolve() != path.parent or "Profile" not in host:
        raise ValueError("Start a fresh test with this ModKit to collect per-player evidence.")
    guest = host.get("Guest")
    if guest:
        for location, prefix in (("UserDir", "Play-"), ("InstalledRoot", "TestInstall-")):
            root = Path(guest[location]).resolve(strict=True)
            if root.parent != path.parent.parent or not root.name.startswith(prefix):
                raise ValueError("Guest test folder is outside this cook attempt.")
    return host


def launch_guest(tools, job_path, job, request):
    host = local_launch(tools, job_path, job)
    if host["Scenario"] != "LateJoin" or host["Guest"]["Status"] != "prepared":
        raise ValueError("Start a new late join test first. A guest can launch only once.")
    guest = host["Guest"]
    if tools["installed_fingerprint"](guest["InstalledRoot"]) != guest["Fingerprint"]:
        raise ValueError("The prepared guest installation has changed. Start a fresh test.")
    process = spawn(tools, job, guest, request.get("headless", False))
    tools["write"](job["LastLaunch"], host)
    return host, [process]


EVENT = re.compile(r"stage=(\S+) result=(\S+) subject=(.*?) \| (.*)")


def player_report(player):
    root = Path(player["UserDir"])
    events = {key(m): dict(ContentId=m["ContentId"], Version=m["Version"]) for m in player["Profile"]["Mods"]}
    for identity in player.get("Omitted", []):
        events[identity.casefold()] = dict(ContentId=identity, Version="omitted")
    result = dict(Role=player["Role"], Status=player["Status"], Content=list(events.values()), JoinObserved=False)
    if player.get("Error"):
        result["FirstFailure"] = player["Error"]
    if player.get("LanWarning"):
        result["LanWarning"] = player["LanWarning"]
    logs = root / "Saved/Logs"
    files = sorted(logs.glob("ModDiagnostics-*.log*"), key=lambda f: f.stat().st_mtime_ns)
    for path in files:
        with path.open(encoding="utf-8-sig", errors="replace") as stream:
            for line in stream:
                match = EVENT.search(line)
                if not match:
                    continue
                stage, state, subject, detail = match.groups()
                state = state.split("::")[-1]
                if subject == "Session" and state == "OK":
                    if stage == "RemotePostLogin":
                        result["JoinObserved"] = True
                    elif stage == "Playtest":
                        result["Status"] = "game started"
                    continue
                row = events.get(subject.casefold())
                if row is None:
                    continue
                if state in ("Failed", "Error", "Denied", "Rejected", "Blocked", "Skipped"):
                    problem = f"{subject} / {stage} / {state} — {detail[:800]}"
                    row.setdefault("FirstFailure", problem)
                    result.setdefault("FirstFailure", problem)
                elif state in ("Active", "OK", "Succeeded", "Ready"):
                    row["LastSuccess"] = stage + " / " + state
                if stage == "GameFeatureActivation":
                    row["Activation"] = state
    # Shipping can compile out game.log. The per-launch session journal records
    # gameplay roles separately from lobby membership (Joined before travel).
    if player["Role"] == "Guest":
        for path in (root / "Saved/Config/CrashReportClient").glob("*/KLETKA-session.log"):
            try:
                lines = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
            except OSError:
                continue  # The crash reporter can move this attachment while running.
            for line in lines:
                fields = dict(part.split("=", 1) for part in line.split() if "=" in part)
                if fields.get("networkRole") == "Client" and fields.get("experience"):
                    result["ClientExperience"] = fields["experience"]
                if fields.get("sessionState") == "Joined":
                    result["LobbyJoined"] = True
    log = root / "game.log"
    if log.is_file():
        with log.open("rb") as stream:
            stream.seek(max(0, log.stat().st_size - 8 * 1024 * 1024))
            for line in stream:
                if b"LogNet: Join succeeded:" in line:
                    result["JoinObserved"] = True
                if b"Network Failure:" in line or b"TravelFailure:" in line:
                    result.setdefault("NetworkFailure", line.decode("utf-8", "replace").strip()[:500])
    if "Migration" in player:
        result["CopiedSaves"] = len(player["Migration"]["Saves"])
        result["ProfileChanges"] = player["Migration"]["Changes"]
    return result


def report(tools, launch):
    players = [player_report(launch)]
    if launch.get("Guest"):
        players.append(player_report(launch["Guest"]))
    path = Path(launch["UserDir"]) / "test-report.json"
    tools["write"](path, dict(Scenario=launch["Scenario"], Players=players))
    lines = [launch["Scenario"] + " — observed events only"]
    for row in players:
        lines.append(row["Role"] + " / " + row["Status"])
        if row.get("LanWarning"):
            lines.append(row["LanWarning"])
        if row.get("FirstFailure") and not any(m.get("FirstFailure") == row["FirstFailure"] for m in row["Content"]):
            lines.append(row["FirstFailure"])
        for mod in row["Content"]:
            lines.append(f"{mod['ContentId']} {mod['Version']} — {mod.get('LastSuccess', 'no success recorded')}")
            if mod.get("Activation") and mod["Activation"] != "Active":
                lines.append("Last activation state: " + mod["Activation"])
            if mod.get("FirstFailure"):
                lines.append(mod["FirstFailure"])
        if row.get("NetworkFailure"):
            lines.append(row["NetworkFailure"])
        if row.get("CopiedSaves"):
            lines.extend([f"{row['CopiedSaves']} saves copied. Confirm load in game.", *row["ProfileChanges"]])
    if len(players) > 1:
        if players[0]["JoinObserved"]:
            lines.append("Host logged a network join.")
        if players[1].get("ClientExperience"):
            lines.append("Guest entered a network game: " + players[1]["ClientExperience"])
        elif players[1].get("LobbyJoined"):
            lines.append("Guest joined the lobby. Loading into the network game is unconfirmed.")
        elif not players[0]["JoinObserved"]:
            lines.append("Guest join unconfirmed.")
    return "\n".join([*lines, str(path)])


def queue_desktop(tools, project, plugin, engine, executable):
    bases = tools["read"](project / "Config/ModKitCookingBases.json")
    defaults = set(bases["DefaultReleases"])
    linux = [project / "Releases" / b["Release"] / "cooking-base.json"
             for b in bases["Bases"] if b["Platform"] == "Linux" and b["Release"] in defaults]
    if len(linux) != 1:
        raise ValueError("Install a ModKit with one current Linux base.")
    tools["linux_base"](project, linux[0])
    source = tools["source_fingerprint"](plugin)
    directory = project / "Saved/AtlasAuthoring/Queues" / uuid.uuid4().hex
    directory.mkdir(parents=True)
    receipt = directory / "desktop.json"
    stages = {"Win64": {"Status": "queued"}, "Linux": {"Status": "queued"}}
    state = dict(Stages=stages, Status="running", Plugin=str(plugin))
    tools["write"](receipt, state)

    def advance():
        # One canonical worker at a time. Never auto-replace an existing release pin.
        for platform, target in stages.items():
            try:
                if tools["source_fingerprint"](plugin) != source:
                    raise ValueError("The mod changed between builds. Save it and restart the queue.")
                path = tools["start"](project, plugin, engine, executable if platform == "Win64" else "",
                                      str(linux[0]) if platform == "Linux" else "")
                target.update(Status="cooking", Job=str(path))
                tools["write"](receipt, state)
                while True:
                    yield
                    job = tools["read_job"](path)
                    if job["Status"] not in ("starting", "cooking"):
                        break
                if job["Status"] != "cooked":
                    raise ValueError(job.get("Error") or job["Status"])
                if job["SourceFingerprint"] != source or tools["source_fingerprint"](plugin) != source:
                    raise ValueError("The worker cooked a different source revision.")
                admission = job.get("ReceivingGameCheck", {})
                if admission.get("Admitted") is not True:
                    raise ValueError(admission.get("Reason") or "No receiving game admission result.")
                target.update(Status="verified", Receipt=tools["digest"](Path(job["Package"]) / "ams_cooked.json"))
            except (ValueError, KeyError, OSError, TypeError) as exc:
                target.update(Status="failed", Error=str(exc))
            tools["write"](receipt, state)
        state["Status"] = "verified" if all(s["Status"] == "verified" for s in stages.values()) else "failed"
        tools["write"](receipt, state)
    return advance(), receipt, state
