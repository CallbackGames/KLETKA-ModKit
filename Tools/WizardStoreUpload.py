# Copyright Callback LLP. All Rights Reserved.
"""Publish a verified ModKit cook in a separate process so Unreal stays responsive."""
import argparse
from contextlib import contextmanager
import os
from pathlib import Path
import queue
import sys
import threading
import webbrowser

# The editor launches this file with isolated Python. Only import adjacent ModKit tools.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import ModIoPublisher
import ContentModWorkflow as workflow
import PublishContentMod as packages
import SteamWorkshopMetadata as workshop


@contextmanager
def locked(path):
    import msvcrt
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as lock:
        if lock.tell() == 0:
            lock.write(b"0")
            lock.flush()
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise RuntimeError("Another upload of this mod to this store is still running.") from None
        try:
            yield
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def save_state(path, state):
    temporary = path.with_suffix(".tmp")
    packages.write(temporary, state)
    os.replace(temporary, path)


def steam_client(game, config):
    candidates = {p.resolve() for parent in list(Path(game).resolve().parents)[:4]
                  for p in parent.glob("Engine/Binaries/ThirdParty/Steamworks/Steamv164/Win64/steam_api64.dll")}
    if not Path(game).is_file() or len(candidates) != 1:
        raise ValueError("Choose the installed Steam game executable in Packaged Game.")
    return workshop.Steam(candidates.pop(), int(config["SteamWorkshop"]["GameId"]))


def modio_session(config, game, agreed, notify, email_login):
    api = ModIoPublisher.ModIo(config["ModIo"])
    if email_login:
        email_login(api)
    else:
        steam = steam_client(game, config)
        try:
            notify("Signing in to mod.io with the Steam account...")
            api.authenticate(steam, agreed)
        finally:
            steam.close()
    return api


def publish(job_path, provider, existing="", confirmed=False, agreed=False, notify=lambda text: None,
            email_login=None, *, update_release=False, dependency_folder=None, game_executable="", confirm_legacy=None,
            workshop_cover=None, upload_gallery=True, expected_release=None, listing_only=False,
            listing_platform="Win64", update_description=False):
    job_path = Path(job_path).resolve(strict=True)
    if listing_only:
        if (provider != "SteamWorkshop" or not confirmed or expected_release or job_path.suffix.lower() != ".uplugin"
                or listing_platform not in ("Win64", "Linux")):
            raise ValueError("Confirm the Workshop item and select its platform before updating the page.")
        existing = packages.numeric_id(existing, "Workshop item ID")
        job = dict(Project=Path(__file__).resolve().parents[1], Plugin=job_path, TargetPlatform=listing_platform)
    else:
        job = packages.read(job_path)
    project = Path(job["Project"])
    config = packages.read(project / "Config/ModKitPublishing.json")
    if provider not in ("SteamWorkshop", "ModIo"):
        raise ValueError("Select Steam Workshop or mod.io.")
    if update_release and (not existing or not confirmed):
        raise ValueError("Enter and confirm the item ID to update an existing release.")
    if existing and not confirmed:
        raise ValueError("Confirm the existing store item in the wizard before uploading.")
    author = packages.read(Path(job["Plugin"]).parent / "ams_manifest.json")
    content = author["contentId"]
    state_path = packages.store_target_path(project, config, provider, content, job.get("TargetPlatform", "Win64"))
    with locked(state_path.with_suffix(".lock")):
        item, previous = packages.store_target(state_path, provider, content)
        if existing and item and existing != item:
            raise ValueError("This ContentId is already bound to item " + item)
        if expected_release and item and not existing:
            raise ValueError("Found an existing item. Reopen Publish to all and confirm ID " + item + ".")
        if previous and not item and not existing and any(previous.glob(".*-create-pending")):
            raise RuntimeError("The result of the previous creation is unknown. Find the item in your store account and confirm its ID in the wizard.")
        if listing_only:
            row = packages.release_panel(project, author, listing_platform)["Stores"][provider]
            if row["Conflict"] or (row["Item"] and row["Item"] != existing):
                raise ValueError("The Workshop item ID conflicts with the saved mod or publication history.")
            card = author["profile"]["card"]
            cover, gallery = "", []
            if workshop_cover or upload_gallery:
                covers, screenshots = packages.workshop_images(job_path.parent, card)
                cover, gallery = workshop.workshop_media(job_path.parent, set(covers.values()), workshop_cover,
                                                          screenshots if upload_gallery else [])
            description = (card.get("description") or card.get("shortDescription", "")) if update_description else None
            notify("Checking the Workshop owner and updating the page only...")
            client = steam_client(game_executable, config)
            try:
                # Never replace the last verified file receipt with a page edit.
                return workshop.update_listing(client, int(existing), content, packages.STORE_PLATFORMS[listing_platform],
                                               description, cover, gallery)
            finally:
                client.close()
        notify("Checking the saved sources, game build and cooked files...")
        record = packages.prepare(job_path, provider, existing or item, confirmed or bool(item), create_modio=True,
                                  update_release=update_release, dependency_roots=[dependency_folder] if dependency_folder else (),
                                  game_executable=game_executable, workshop_cover=workshop_cover, upload_gallery=upload_gallery)
        bundle = Path(record["Bundle"])
        if expected_release and (record["ContentId"] != expected_release["ContentId"]
                or record["Version"] != expected_release["Version"]
                or record["Platforms"] != [packages.STORE_PLATFORMS[expected_release["Platform"]]]
                or record["Files"]["ams_cooked.json"] != expected_release["Receipt"]):
            raise ValueError("The reviewed build changed. Reopen Publish to all before continuing.")
        # Keep the creation receipt across preparing a fresh bundle if the first transfer was interrupted.
        if provider == "SteamWorkshop" and previous and (previous / "workshop-target.json").is_file():
            receipt = packages.read(previous / "workshop-target.json")
            if receipt.get("ContentId") == content and str(receipt.get("PublishedFileId")) == (existing or item):
                packages.write(bundle / "workshop-target.json", receipt)
        # A cancelled migration must not pin a previously unbound project to the entered ID.
        if provider != "SteamWorkshop" or not update_release or item:
            save_state(state_path, dict(Bundle=str(bundle), Item=existing or item))
        client = None
        try:
            if provider == "SteamWorkshop":
                library = Path(record["SteamApiLibrary"])
                if packages.digest(library) != record["SteamApiSha256"]:
                    raise ValueError("Steamworks changed since verification.")
                client = workshop.Steam(library, int(record["GameId"]))
                notify("Uploading Workshop files and checking the listing and images...")
                result = workshop.upload(client, bundle, packages.read(bundle / "publish.json"),
                                         confirm_legacy=confirm_legacy if update_release else None)
            else:
                api = modio_session(config, job["GameExecutable"], agreed, notify, email_login)
                notify("Uploading the mod.io release and checking the file hash...")
                result = ModIoPublisher.publish(api, bundle, record, state_path.with_suffix(".multipart"))
            save_state(state_path, dict(Bundle=str(bundle), Item=result["PublishedFileId"]))
            return result
        finally:
            if client:
                client.close()


def migration_prompt(item, title, replacement, content_id, platform):
    return (f'Steam Workshop #{item} — {title or "(untitled)"}\n\n'
            f'This is your older Workshop item. Replace its files, listing and metadata with '
            f'"{replacement}" ({platform}) and bind it to {content_id}?\n\n'
            'The Workshop ID and visibility will stay the same. Existing subscribers will receive the update. '
            'Continue only if this is the same mod.')


def batch_targets(panel, selected):
    """Keep distinct page identities and force review for every destination."""
    plan = []
    for store, label in packages.STORE_LABELS.items():
        if store not in selected:
            continue
        row = panel["Stores"][store]
        item = packages.numeric_id(selected[store], label, optional=True)
        if row["Conflict"] or (row["Item"] and row["Item"] != item):
            raise ValueError(f"{label} has an existing binding. Check the item ID before continuing.")
        plan.append((store, item))
    if not plan:
        raise ValueError("Choose at least one store.")
    return plan


def review_batch(args, panel, name):
    import tkinter as tk
    from tkinter import ttk, messagebox
    root = tk.Tk()
    root.title("KLETKA ModKit | Publish to all")
    frame = ttk.Frame(root, padding=16)
    frame.pack(fill="both", expand=True)
    ttk.Label(frame, text=f'{name}   |   {panel["Version"]}   |   {panel["Platform"]}',
              font=("Segoe UI", 13)).grid(row=0, columnspan=4, sticky="w", pady=(0, 10))
    for col, title in enumerate(("Store", "Last upload", "Local receipt", "Existing item ID")):
        ttk.Label(frame, text=title).grid(row=1, column=col, sticky="w", padx=6)
    choices, plan = {}, []
    for index, (store, label) in enumerate(packages.STORE_LABELS.items(), start=2):
        row = panel["Stores"][store]
        enabled = tk.BooleanVar(value=not row["Current"] and not row["Conflict"])
        item = tk.StringVar(value=(args.item if store == args.selected_store and args.item else row["Item"]))
        choices[store] = enabled, item
        ttk.Checkbutton(frame, text=label, variable=enabled).grid(row=index, column=0, sticky="w", padx=6, pady=5)
        ttk.Label(frame, text=row["Version"] or "—").grid(row=index, column=1, sticky="w", padx=6)
        ttk.Label(frame, text=row["Status"]).grid(row=index, column=2, sticky="w", padx=6)
        ttk.Entry(frame, textvariable=item, width=23).grid(row=index, column=3, sticky="ew", padx=6)
    ttk.Label(frame, text="Existing items keep their visibility. Blank IDs create private items.\n"
              "Review each store before sending the same cooked build. You can stop after either upload.",
              justify="left").grid(row=4, columnspan=4, sticky="w", pady=10)

    def accept():
        try:
            plan.extend(batch_targets(panel, {key: item.get() for key, (enabled, item) in choices.items() if enabled.get()}))
        except ValueError as error:
            messagebox.showerror("Check destinations", str(error), parent=root)
            return
        root.destroy()

    ttk.Button(frame, text="Review selected stores", command=accept).grid(row=5, column=3, sticky="e")
    root.mainloop()
    return plan


def publish_all(args):
    job = packages.read(args.job)
    folder = Path(job["Package"])
    manifest = packages.read(folder / "ams_manifest.json")
    receipt = folder / "ams_cooked.json"
    platform = packages.read(receipt)["Platform"]
    pin = packages.digest(receipt)
    packages.check_published_pins(job["Project"], manifest, {platform: pin})
    panel = packages.release_panel(job["Project"], manifest, platform, pin)
    plan = review_batch(args, panel, manifest["profile"]["displayName"])
    for index, (store, item) in enumerate(plan):
        stage = argparse.Namespace(**vars(args))
        stage.provider, stage.item, stage.batch = store, item, True
        stage.update_release = stage.confirm_existing = bool(item)
        stage.expected_release = panel
        stage.next_store = packages.STORE_LABELS[plan[index + 1][0]] if index + 1 < len(plan) else ""
        if not dialog(stage):
            break


def image_previews(folder, choices):
    """Make a bounded PNG thumbnail of each local image, including alternate covers."""
    relative = list(dict.fromkeys(filter(None, choices)))
    _, paths = workshop.workshop_media(folder, set(relative), "", relative)
    with workshop.prepared_images(paths, thumbnails=True) as images:
        return {key: images[name] for key, name in zip(relative, paths)}


def draw_previews(frame, selection, images):
    import tkinter as tk
    from tkinter import ttk
    for widget in frame.winfo_children():
        widget.destroy()
    if not selection:
        return
    canvas = tk.Canvas(frame, height=126, width=500, borderwidth=0, highlightthickness=0)
    canvas.pack(fill="x")
    strip = ttk.Frame(canvas)
    canvas.create_window((0, 0), anchor="nw", window=strip)
    scroll = ttk.Scrollbar(frame, orient="horizontal", command=canvas.xview)
    canvas.configure(xscrollcommand=scroll.set)
    for label, name in selection:
        image = images[name]
        cell = ttk.Frame(strip, padding=(6, 0))
        cell.pack(side="left", anchor="n")
        if image.get("error"):
            ttk.Label(cell, text=f"{label} · {Path(name).name}\nCannot prepare", wraplength=112,
                      foreground="#a52b17").pack()
            continue
        picture = tk.PhotoImage(data=image["thumbnail"], format="png")
        size = f"{image['size'] / 1000:.1f} kB"
        if image['original_size'] != image['size']:
            size = f"{image['original_size'] / 1e6:.2f} MB → {size}"
        tile = ttk.Label(cell, image=picture, compound="top", justify="center",
                         text=f"{label} · {image['dimensions']}\n{size}")
        tile.image = picture
        tile.pack()

    def adjust(_event):
        canvas.configure(scrollregion=canvas.bbox("all"), height=strip.winfo_reqheight())
        if strip.winfo_reqwidth() > canvas.winfo_width():
            scroll.pack(fill="x")
        else:
            scroll.pack_forget()
            canvas.xview_moveto(0)
    strip.bind("<Configure>", adjust)
    canvas.bind("<Configure>", adjust)


def dialog(args):
    import tkinter as tk
    from tkinter import ttk, messagebox, simpledialog
    root = tk.Tk()
    action = "Update existing release" if args.update_release else "Publish privately"
    listing_only = getattr(args, "listing_only", False)
    if args.check_target:
        action = "Check mod.io target"
    elif listing_only:
        action = "Update Workshop page only"
    root.title("KLETKA ModKit | " + action)
    root.minsize(525, 280)
    frame = ttk.Frame(root, padding=16)
    frame.pack(fill="both", expand=True)
    job = None if args.check_target or listing_only else packages.read(args.job)
    plugin = args.job if job is None else Path(job["Plugin"])
    manifest = packages.read(plugin.parent / "ams_manifest.json")
    label = packages.STORE_LABELS[args.provider]
    next_store = getattr(args, "next_store", "")
    proceed = False

    def continue_batch():
        nonlocal proceed
        proceed = True
        close()
    ttk.Label(frame, text=manifest["profile"]["displayName"], font=("Segoe UI", 14)).pack(anchor="w")
    if args.check_target:
        ttk.Label(frame, text=f'Mod.io item {args.item} | {manifest["contentId"]}').pack(anchor="w")
        status = tk.StringVar(value="Sign in to verify access and the content identity.")
    elif listing_only:
        ttk.Label(frame, text=f'Workshop #{args.item}  |  {args.listing_platform}  |  {manifest["contentId"]}').pack(anchor="w")
        ttk.Label(frame, text="Only selected page details will change. Files, version and visibility stay the same.").pack(anchor="w", pady=5)
        status = tk.StringVar(value="Review the changes before updating.")
    else:
        ttk.Label(frame, text=f'{label}  |  {manifest["release"]["version"]}  |  {job["BaseRelease"]}').pack(anchor="w")
        receipt = packages.read(Path(job["Package"]) / "ams_cooked.json")
        summary = workflow.release_summary(job["Project"], manifest, receipt, job)
        details = ttk.Frame(frame)
        details.pack(fill="x")
        report = tk.Text(details, wrap="word", width=64, height=6)
        report.insert("1.0", "\n".join(f"{k}: {v}" for k, v in summary.items()))
        scrollbar = ttk.Scrollbar(details, command=report.yview)
        report.configure(state="disabled", yscrollcommand=scrollbar.set)
        show_report = tk.BooleanVar()
        def toggle_report():
            if show_report.get():
                scrollbar.pack(side="right", fill="y")
                report.pack(fill="x")
            else:
                report.pack_forget()
                scrollbar.pack_forget()
        ttk.Checkbutton(details, text="Release details", variable=show_report, command=toggle_report).pack(anchor="w")
        ttk.Label(frame, text=("Keep current store visibility. " if args.update_release else "Visibility: Private. ") + ("Update item " + args.item if args.item else "Create or resume this mod's store item.")).pack(anchor="w", pady=5)
        status = tk.StringVar(value="Ready to publish.")
    messages = queue.Queue()
    covers, images, screenshots = {}, {}, []
    cover = tk.StringVar()
    gallery = tk.BooleanVar(value=not listing_only)
    description = tk.BooleanVar(value=False)
    def selection():
        chosen = covers.get(cover.get())
        return ([("Cover", chosen)] if chosen else []) + (
            [(f"#{i}", path) for i, path in enumerate(screenshots, 1)] if gallery.get() else [])

    if args.provider == "SteamWorkshop" and not args.check_target:
        package = plugin.parent if listing_only else Path(job["Package"])
        try:
            card = packages.read(package / "ams_manifest.json")["profile"]["card"]
            covers, screenshots = packages.workshop_images(package, card)
        except (OSError, KeyError, ValueError) as error:
            if listing_only:
                ttk.Label(frame, text=f"Images unavailable. You can still update the description.\n{error}",
                          wraplength=500, foreground="#a52b17").pack(anchor="w")
            else:
                messagebox.showerror("Workshop media unavailable", f"{error}\nCheck the mod images.", parent=root)
                root.destroy()
                return
        if args.item:
            covers["Keep current Workshop cover"] = ""
        if covers:
            cover.set("Keep current Workshop cover" if listing_only else next(iter(covers)))
            row = ttk.Frame(frame)
            row.pack(fill="x", pady=4)
            ttk.Label(row, text="Workshop cover").pack(side="left", padx=(0, 8))
            ttk.Combobox(row, textvariable=cover, values=list(covers), state="readonly").pack(side="left", fill="x", expand=True)
        if screenshots:
            ttk.Checkbutton(frame, variable=gallery,
                            text=f"Upload gallery in order ({len(screenshots)})").pack(anchor="w")
            if args.item:
                ttk.Label(frame, text="Replaces image slots from the start. Extra images and videos stay.").pack(anchor="w")
        if listing_only:
            ttk.Checkbutton(frame, variable=description, text="Replace description with the saved mod description").pack(anchor="w", pady=(5, 0))
        preview = ttk.Frame(frame)
        preview.pack(fill="x", pady=6)
        if any(covers.values()):
            ttk.Label(frame, text="Large images are resized for Workshop. Your originals stay unchanged.").pack(anchor="w")
            ttk.Label(preview, text="Preparing previews…").pack(anchor="w")
            def preview_worker():
                try:
                    messages.put(("preview", image_previews(package, covers.values())))
                except Exception as error:
                    messages.put(("preview_error", str(error)))
            threading.Thread(target=preview_worker).start()
    terms = tk.BooleanVar(value=False)
    method = tk.StringVar(value="Steam")
    if args.provider == "ModIo":
        ttk.Combobox(frame, textvariable=method, values=["Steam", "Email"], state="readonly").pack(anchor="w")
        links = ttk.Frame(frame)
        links.pack(anchor="w")
        for title, url in (("Terms of Use", "https://mod.io/terms"), ("Privacy Policy", "https://mod.io/privacy")):
            ttk.Button(links, text=title, command=lambda dest=url: webbrowser.open(dest)).pack(side="left")
        ttk.Checkbutton(frame, text="I agree to the mod.io Terms of Use and Privacy Policy", variable=terms).pack(anchor="w")
    ttk.Label(frame, textvariable=status, wraplength=510).pack(anchor="w", pady=8)
    running = False

    def begin():
        nonlocal running
        if running:
            return
        use_email = args.provider == "ModIo" and method.get() == "Email"
        address = simpledialog.askstring("mod.io sign-in", "Email address", parent=root) if use_email else None
        agreed = terms.get()
        selected_cover, upload_gallery = covers.get(cover.get()), gallery.get()
        update_description = description.get()
        if args.provider == "SteamWorkshop":
            selected = selection()
            if listing_only and not (selected or update_description):
                status.set("Select a cover, gallery or description to update.")
                return
            for _, path in selected:
                if path not in images or images[path].get("error"):
                    status.set(images.get(path, {}).get("error", "Wait for the selected image previews."))
                    return
        if use_email and not address:
            return
        if use_email and not agreed:
            status.set("Review and accept the mod.io terms to continue with email sign-in.")
            return
        running = True
        button.state(["disabled"])

        def email_login(api):
            api.request("POST", "/oauth/emailrequest", {"email": address})
            reply = queue.Queue()
            messages.put(("code", reply))
            code = reply.get()
            if not code:
                raise RuntimeError("Email sign-in was cancelled.")
            api.token = api.request("POST", "/oauth/emailexchange", {"email": address, "security_code": code})["access_token"]

        def confirm_legacy(*details):
            reply = queue.Queue()
            messages.put(("migration", (migration_prompt(*details), reply)))
            return reply.get()

        def worker():
            try:
                if args.check_target:
                    config = packages.read(Path(__file__).resolve().parents[1] / "Config/ModKitPublishing.json")
                    api = modio_session(config, args.game, agreed, lambda s: messages.put(("status", s)), email_login if use_email else None)
                    visibility = ModIoPublisher.check_target(api, args.item, manifest["contentId"])
                    messages.put(("checked", f"Account can read item {args.item}. ContentId matches. Visibility: " + ("Public" if visibility else "Private")))
                    return
                result = publish(args.job, args.provider, args.item, args.confirm_existing, agreed,
                                 lambda update: messages.put(("status", update)), email_login if use_email else None,
                                 update_release=args.update_release, dependency_folder=args.dependency_folder,
                                 game_executable=args.game, confirm_legacy=confirm_legacy,
                                 workshop_cover=selected_cover, upload_gallery=upload_gallery,
                                 listing_only=listing_only, listing_platform=getattr(args, "listing_platform", "Win64"),
                                 update_description=update_description,
                                 expected_release=getattr(args, "expected_release", None))
                messages.put(("success", result))
            except Exception as error:
                messages.put(("error", str(error)))
        threading.Thread(target=worker, daemon=True).start()

    def refresh():
        nonlocal running, timer
        while not messages.empty():
            kind, value = messages.get_nowait()
            if kind == "preview":
                images.update(value)
                def redraw(*_):
                    draw_previews(preview, selection(), images)
                cover.trace_add("write", redraw)
                gallery.trace_add("write", redraw)
                redraw()
            elif kind == "preview_error":
                for widget in preview.winfo_children():
                    widget.destroy()
                for path in covers.values():
                    images[path] = dict(error=value)
                ttk.Label(preview, text=value, wraplength=510, foreground="#a52b17").pack(anchor="w")
            elif kind == "code":
                value.put(simpledialog.askstring("mod.io sign-in", "Code from mod.io", parent=root))
            elif kind == "migration":
                prompt, reply = value
                approved = False
                try:
                    approved = messagebox.askyesno("Update older Workshop item?", prompt, parent=root,
                                                    default=messagebox.NO, icon=messagebox.WARNING)
                except tk.TclError:
                    approved = False
                finally:
                    reply.put(approved)
            elif kind == "checked":
                running = False
                status.set(value)
                button.state(["!disabled"])
            elif kind == "success":
                running = False
                lines = [f"Item {value['PublishedFileId']} · {value['Visibility']}", value["ProviderStatus"]]
                lines.extend(value.get("MediaStatus", []))
                if value.get("SkippedTags"):
                    lines.append("Tags unavailable in this store: " + ", ".join(value["SkippedTags"]))
                lines.extend(value.get("DependencyWarnings", []))
                status.set("\n".join(lines))
                if next_store:
                    button.configure(text="Continue to " + next_store, command=continue_batch)
                else:
                    button.configure(text="Open store item", command=lambda url=value["Url"]: webbrowser.open(url))
                button.state(["!disabled"])
            elif kind == "error":
                running = False
                status.set(value)
                button.state(["!disabled"])
            else:
                status.set(value)
        timer = root.after(150, refresh)

    def close():
        if running:
            messagebox.showinfo("Upload in progress", "Wait for the store receipt before closing this window.")
        else:
            root.after_cancel(timer)
            root.destroy()
    button = ttk.Button(frame, text=action, command=begin)
    button.pack(anchor="e")
    root.protocol("WM_DELETE_WINDOW", close)
    timer = root.after(150, refresh)
    root.mainloop()
    return proceed


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("job", type=Path)
    parser.add_argument("provider", choices=("SteamWorkshop", "ModIo", "All"))
    parser.add_argument("--selected-store", choices=tuple(packages.STORE_LABELS))
    parser.add_argument("item", nargs="?", default="")
    parser.add_argument("--confirm-existing", action="store_true")
    parser.add_argument("--update-release", action="store_true")
    parser.add_argument("--listing-only", action="store_true", help="Update the saved mod description or images on an existing Workshop item without cooking.")
    parser.add_argument("--listing-platform", choices=("Win64", "Linux"), default="Win64")
    parser.add_argument("--check-target", action="store_true", help="Read an existing mod.io item before cooking; pass a mod plugin descriptor instead of a job.")
    parser.add_argument("--game", default="")
    parser.add_argument("--dependency-folder", type=Path)
    arguments = parser.parse_args()
    if arguments.listing_only and (arguments.provider != "SteamWorkshop" or arguments.check_target or
                                   not arguments.item or not arguments.confirm_existing):
        parser.error("--listing-only requires a confirmed existing Steam Workshop item")
    if arguments.provider == "All":
        try:
            publish_all(arguments)
        except Exception as error:
            from tkinter import messagebox
            messagebox.showerror("Could not publish both stores", str(error))
    else:
        dialog(arguments)
