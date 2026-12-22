# Copyright Callback LLP. All Rights Reserved.
"""Offline checks for the selected editor feature. No launches, uploads or installation."""
from pathlib import Path
import runpy


doctor = runpy.run_path(str(Path(__file__).with_name("ModDoctor.py")))
tools, tests = doctor["workflow"], doctor["playtest"]
publisher = runpy.run_path(str(Path(__file__).with_name("PublishContentMod.py")))


def _play_plans(project, job, request, add):
    packages, plan, changes = tests["resolve"](tools, project, job, request, admission=False)
    if changes:
        add("Profile", "fail", " / ".join(changes), "Compare Profile or clear the selected test profile.")
    else:
        add("Profile", "ok", f"{len(packages)} package(s) for {plan['Platform']}.")
    if plan["Platform"] != "Win64":
        add("Playtests", "unverified", "Verify gameplay on the target platform.")
        return
    main = tools["read"](Path(job["Package"]) / "ams_manifest.json")["package"]
    network = main.get("network", {})
    scenarios = ["Single"]
    if main.get("multiplayerScope") != "OfflineOnly":
        scenarios.extend(["Pair", "LateJoin"])
        if network.get("bCosmeticOnly") and not network.get("bClientRequired") and not network.get("bServerRequired"):
            scenarios.append("HostOnly")
        if main.get("dependencies"):
            scenarios.append("MissingDependency")
    for scenario in scenarios:
        try:
            guest, omitted = tests["guest_packages"](tools, scenario, packages)
        except ValueError as exc:
            add(scenario, "unverified", exc)
            continue
        detail = f"{len(packages)} host, {len(guest)} guest" if scenario != "Single" else f"{len(packages)} local"
        if omitted:
            detail += ". Guest omits " + ", ".join(omitted)
        add(scenario, "ok", f"Package plan only — {detail}.")
    if request.get("previous_launch"):
        trial = tests["upgrade_saves"](tools, project, request["previous_launch"], plan, None, inspect_only=True)
        add("Upgrade", "unverified", f"{len(trial['Saves'])} isolated save(s), {len(trial['Changes'])} profile change(s).",
            "Run Upgrade and confirm restore in the game.")
    else:
        add("Upgrade", "unverified", "No previous isolated launch selected.", "For updates, run Upgrade with an earlier test.")


def check(project, plugin, request, editor_checks, native_check):
    project = Path(project).resolve()
    full = request["operation"] == "check_release"
    folder = request.get("test_dependency_folder")
    roots = [project / folder] if folder else []
    executable = request.get("game_executable", "")
    result = doctor["diagnose"](project, plugin, executable=executable, linux_receipt=request.get("linux_base", ""),
                                dependency_roots=roots, native_check=native_check)
    rows = result["checks"]

    def add(stage, status, message, action=""):
        rows.append(dict(stage=stage, status=status, message=doctor["_public"](message), action=action))

    for row in editor_checks:
        add(**row)
    if full and result["job_path"]:
        path = Path(result["job_path"])
        provider = request.get("publish_provider", "Manual")
        try:
            job = tools["read"](path)
            if Path(job["Package"]).resolve() != Path(result["package"]).resolve():
                raise ValueError("Selected cook changed during the check. Check again.")
            _play_plans(project, job, request, add)
        except doctor["INPUT_ERRORS"] as error:
            pending = "receiving game must verify" in str(error)
            add("Playtests", "unverified" if pending else "fail", error, "Review Cook & Test and run Test in Game.")
        if request.get("tester_download"):
            try:
                tests["verify_download"](tools, {"Package": result["package"]}, project / request["tester_download"])
                add("Tester download", "ok", "Matches the selected cook.")
            except doctor["INPUT_ERRORS"] as error:
                add("Tester download", "fail", error, "Check the selected download folder.")
        try:
            release = publisher["prepare"](path, provider, request.get("published_item_id", "").strip(),
                request.get("confirm_publish_target", False), create_modio=True, dependency_roots=roots,
                game_executable=executable, check_only=True)
            add(provider, "ok", f"{release['Platform']} local publication checks. Receipt {release['Receipt'][:12]}.")
            for warning in release["DependencyWarnings"]:
                add(provider, "warning", warning, "Verify this dependency on the store.")
            for field in ("Verified release targets", "Public host (manifest)", "Multiplayer", "Crossplay (manifest)", "Conflicts"):
                add(field, "info", release["ReleaseSummary"][field])
        except doctor["INPUT_ERRORS"] as error:
            add(provider, "fail", error, "Review Store & Export and the current build.")
    elif full:
        add("Publication", "unverified", "No verified package to check.", "Cook Mod and repeat this check.")
    status = next(level for level in ("fail", "warning", "unverified", "ok") if any(r["status"] == level for r in rows))
    labels = {"fail": "Errors found", "warning": "Review warnings", "unverified": "Checks outstanding", "ok": "Local checks passed"}
    order = ("fail", "warning", "unverified", "ok", "info")
    lines = []
    for level in order:
        for row in rows:
            if row["status"] == level:
                lines.append(f"[{level.upper()}] {row['stage']} — {row['message']} {row['action']}".rstrip())
    if full:
        lines.append("Offline check only. No clients launched, saves changed or store requests sent. "
                     "Package plans do not verify joining or restoring a run.")
    return dict(status=status, summary=f"{result['content_id'] or Path(plugin).stem} — {labels[status]}",
                checks=rows, check_report="\n\n".join(lines))
