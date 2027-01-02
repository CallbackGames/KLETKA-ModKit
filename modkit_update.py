# Copyright (c) 2026-2027 Callback LLP
# SPDX-License-Identifier: MIT
"""KLETKA ModKit installer. Only manifest-owned, unchanged files may be replaced."""
import argparse
import contextlib
import csv
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from urllib.parse import urlsplit
import uuid
import zipfile

REPOSITORY = "CallbackGames/KLETKA-ModKit"
STATE = ".modkit-update"
MANIFEST = "Config/ModKitReleaseManifest.json"
CATALOG = "Config/ModKitCookingBases.json"
OFFLINE = "KLETKA-ModKit-CookingBases.zip"
MAX_ARCHIVE = 2 * 1024**3
MAX_EXPANDED = 8 * 1024**3


def sha(path):
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def safe_name(name):
    if (not isinstance(name, str) or not name or any(c in name for c in '\\:*?"<>|')
            or name.startswith("/") or any(ord(c) < 32 for c in name)
            or any(p in ("", ".", "..") for p in name.split("/"))):
        raise ValueError("Unsafe package path")
    for p in name.split("/"):
        if (p.endswith((" ", ".")) or p.split(".")[0].upper() in
                {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
                 *(f"LPT{i}" for i in range(1, 10))}):
            raise ValueError("Unsafe Windows filename")
    if name.split("/")[0].lower() in {STATE, ".git", ".p4config", "saved", "deriveddatacache"}:
        raise ValueError("Package must not manage user state")
    return name


def no_links(path):
    path = Path(os.path.abspath(path))
    for p in [*reversed(path.parents), path]:
        if p.exists() or p.is_symlink():
            info = p.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                raise ValueError("Linked/reparse path is not supported: " + str(p))
    return path


def child(root, name):
    return no_links(root / safe_name(name))


def atomic_json(path, data):
    no_links(path)
    fd, name = tempfile.mkstemp(prefix=".writing-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(data, f, indent=2, sort_keys=True)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def fingerprint(path):
    no_links(path)
    if not path.exists():
        return None
    if not path.is_file():
        raise ValueError("Expected file: " + str(path))
    return {"size": path.stat().st_size, "sha256": sha(path)}


@contextlib.contextmanager
def locked(root):
    root = no_links(root)
    if root == root.parent:
        raise ValueError("Choose a dedicated ModKit directory")
    root.mkdir(parents=True, exist_ok=True)
    folder = no_links(root / STATE)
    folder.mkdir(exist_ok=True)
    lock = no_links(folder / "lock").open("a+b")
    try:
        if os.name == "nt":
            import msvcrt
            lock.seek(0)
            if lock.read(1) == b"":
                lock.write(b"\0")
                lock.flush()
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield folder
    finally:
        lock.close()


def editor_closed():
    if os.name == "nt":
        tasklist = Path(os.environ["SystemRoot"]) / "System32/tasklist.exe"
        result = subprocess.run([tasklist, "/FO", "CSV", "/NH"], capture_output=True, check=True,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        rows = csv.reader(io.StringIO(result.stdout.decode(errors="replace")))
        if any(row and re.fullmatch(r"UnrealEditor(?:-[a-zA-Z0-9]+)*\.exe", row[0], re.IGNORECASE) for row in rows):
            raise ValueError("Close Unreal Editor before changing ModKit files")


def inventory(raw, asset):
    if hashlib.sha256(raw).hexdigest() != asset["release_manifest_sha256"]:
        raise ValueError("Release inventory hash mismatch")
    manifest = json.loads(raw.decode("utf-8-sig"))
    if manifest.get("DistributionKind") != asset["kind"]:
        raise ValueError("Distribution kind mismatch")
    entries = manifest["Files"]
    if manifest.get("FileCount") != len(entries):
        raise ValueError("Invalid inventory count")
    files = {}
    for entry in entries:
        name = safe_name(entry["Path"])
        if (not isinstance(entry["Size"], int) or entry["Size"] < 0
                or not re.fullmatch("[a-f0-9]{64}", entry["Sha256"])):
            raise ValueError("Invalid inventory entry")
        files[name] = {"size": entry["Size"], "sha256": entry["Sha256"]}
    if len(files) != len(entries):
        raise ValueError("Duplicate inventory paths")
    files[MANIFEST] = {"size": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
    if len({name.casefold() for name in files}) != len(entries) + 1:
        raise ValueError("Duplicate or reserved inventory paths")
    return files


def unpack(archive, asset, destination):
    if fingerprint(archive) != {"size": asset["size"], "sha256": asset["sha256"]}:
        raise ValueError("Archive SHA-256/size mismatch")
    with zipfile.ZipFile(archive) as z:
        names = z.namelist()
        if len(names) != len({n.casefold() for n in names}):
            raise ValueError("Duplicate package paths")
        for name in names:
            safe_name(name)
        raw = z.read(MANIFEST)
        files = inventory(raw, asset)
        if set(names) != set(files):
            raise ValueError("Unexpected or missing archive files")
        folded = {n.casefold() for n in files}
        for name in files:
            if any(str(p).casefold() in folded for p in PurePosixPath(name).parents if str(p) != "."):
                raise ValueError("File/directory collision")
        total = sum(item["size"] for item in files.values())
        if total > MAX_EXPANDED or shutil.disk_usage(destination.parent).free < total * 3 + 512 * 1024**2:
            raise ValueError("Insufficient free space or oversized package")
        for name, expected in files.items():
            info = z.getinfo(name)
            if (info.is_dir() or stat.S_ISLNK(info.external_attr >> 16)
                    or info.file_size != expected["size"] or info.flag_bits & 1):
                raise ValueError("Invalid archive entry")
            file = child(destination, name)
            file.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info) as src, file.open("xb") as out:
                shutil.copyfileobj(src, out, 1024 * 1024)
            if fingerprint(file) != expected:
                raise ValueError("Extracted file checksum mismatch")
    return files


def restore(root, tx, allow_partial=False):
    meta = read(no_links(tx / "transaction.json"))
    # Validate everything before rolling back even one file.
    for name, operation in meta["operations"].items():
        current = fingerprint(child(root, name))
        allowed = [operation["after"]]
        # A retired cooking base may have been reinstalled from the optional
        # archive. Only its exact original bytes are safe to keep on rollback.
        if allow_partial or (operation["after"] is None and name.startswith("Releases/")):
            allowed.append(operation["before"])
        if current not in allowed:
            raise ValueError("Rollback conflict; user file retained: " + name)
        if operation["before"] is not None:
            if fingerprint(child(tx / "backup", name)) != operation["before"]:
                raise ValueError("Rollback backup damaged: " + name)
    # A crash during rollback is recoverable by the same journal as an interrupted update.
    atomic_json(root / STATE / "pending.json", {"transaction": tx.name})
    for name, operation in reversed(list(meta["operations"].items())):
        target = child(root, name)
        if fingerprint(target) == operation["before"]:
            continue
        if operation["before"] is None:
            target.unlink()
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            # Do not consume the backup, so interrupted rollback can be retried.
            replacement = child(tx / "payload", name)
            replacement.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(child(tx / "backup", name), replacement)
            os.replace(replacement, target)
    atomic_json(root / STATE / "state.json", meta["before_state"])
    pending = root / STATE / "pending.json"
    if pending.exists():
        pending.unlink()
    clean_payload(tx)


def clean_payload(tx):
    """Delete only our verified extraction directory, never a ModKit/user directory."""
    tx = no_links(tx)
    payload = no_links(tx / "payload")
    if (tx.parent.name != "transactions" or tx.parent.parent.name != STATE
            or not re.fullmatch("[a-f0-9]{32}", tx.name)
            or payload.parent != tx):
        raise ValueError("Invalid staging directory")
    if payload.exists():
        for directory, dirs, files in os.walk(payload):
            for name in dirs + files:
                no_links(Path(directory) / name)
        shutil.rmtree(payload)


def install(root, archive, asset, release, fault=None, origin=None, before_commit=None):
    root = no_links(root)
    with locked(root) as folder:
        pending = folder / "pending.json"
        if pending.exists():
            raise ValueError("Interrupted update: run with --recover first")
        old = read(folder / "state.json") if (folder / "state.json").exists() else {}
        if not old and origin:
            # The prior inventory must match an official release or a verified main commit.
            tag, prior = origin
            old = {"schema_version": 1, "repository": REPOSITORY, "kind": prior["kind"],
                   "release": tag, "archive_sha256": prior.get("sha256"),
                   "files": inventory(child(root, MANIFEST).read_bytes(), prior)}
        if old and old.get("kind") != asset["kind"]:
            raise ValueError("Use a separate directory for a different distribution kind")
        tx_id = uuid.uuid4().hex
        tx = no_links(folder / "transactions" / tx_id)
        payload = tx / "payload"
        payload.mkdir(parents=True)
        try:
            new_files = unpack(Path(archive), asset, payload)
            old_files = old.get("files", {})
            operations = {}
            for name in sorted(set(old_files) | set(new_files)):
                target = child(root, name)
                current, before, after = fingerprint(target), old_files.get(name), new_files.get(name)
                if name in old_files:
                    if current != before:
                        raise ValueError("Locally changed SDK file retained: " + name)
                elif current is not None and current != after:
                    raise ValueError("User file would be overwritten; update stopped: " + name)
                if current != after:
                    operations[name] = {"before": current, "after": after}
            if not operations and old:
                return {"unchanged": True, "release": old["release"], "preserved_user_files": True}
            for name, operation in operations.items():
                if operation["before"] is not None:
                    backup = child(tx / "backup", name)
                    backup.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(child(root, name), backup)
                    if fingerprint(backup) != operation["before"]:
                        raise ValueError("SDK changed while creating backup")
            meta = {"before_state": old, "operations": operations}
            atomic_json(tx / "transaction.json", meta)
            # Recheck after potentially slow extraction/copying and before changing root files.
            for name, operation in operations.items():
                if fingerprint(child(root, name)) != operation["before"]:
                    raise ValueError("SDK changed while preparing update")
            if before_commit:
                before_commit()
            atomic_json(pending, {"transaction": tx_id})
        finally:
            # Failure before commit has no recovery journal. Keep any backups and
            # never touch an interrupted transaction, including another attempt.
            if not pending.exists():
                clean_payload(tx)
                if not any(tx.iterdir()):
                    tx.rmdir()
        try:
            for i, (name, operation) in enumerate(operations.items()):
                target = child(root, name)
                if operation["after"] is None:
                    target.unlink()
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    os.replace(child(payload, name), target)
                if fault:
                    fault(i)
            new_state = {"schema_version": 1, "repository": REPOSITORY, "kind": asset["kind"],
                         "release": release, "archive_sha256": asset["sha256"],
                         "files": new_files, "last_transaction": tx_id}
            atomic_json(folder / "state.json", new_state)
            pending.unlink()
        except Exception:
            restore(root, tx, allow_partial=True)
            raise
        clean_payload(tx)
        return {"installed": True, "release": release, "managed_files": len(new_files),
                "preserved_user_files": True, "backup": str(tx / "backup")}


def rollback(root, recover=False):
    root = no_links(root)
    with locked(root) as folder:
        if recover:
            tx_id = read(folder / "pending.json")["transaction"]
        else:
            if (folder / "pending.json").exists():
                raise ValueError("Run --recover before rollback")
            tx_id = read(folder / "state.json").get("last_transaction")
            if not tx_id:
                raise ValueError("No previous managed update to roll back")
        if not re.fullmatch("[a-f0-9]{32}", tx_id):
            raise ValueError("Invalid transaction ID")
        restore(root, no_links(folder / "transactions" / tx_id), allow_partial=recover)
        return {"restored": True, "preserved_user_files": True}


def allowed_url(url):
    u = urlsplit(url)
    if (u.scheme != "https" or u.username or u.password or u.port not in (None, 443)
            or u.hostname not in {"api.github.com", "github.com", "raw.githubusercontent.com", "release-assets.githubusercontent.com",
                                  "objects.githubusercontent.com"}):
        raise ValueError("Unexpected download host")
    return url


class Redirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        allowed_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download(url, destination, limit):
    request = urllib.request.Request(allowed_url(url), headers={"User-Agent": "KLETKA-ModKit-Updater/1"})
    opener = urllib.request.build_opener(Redirect)
    with opener.open(request, timeout=60) as response, Path(destination).open("xb") as output:
        count = 0
        while block := response.read(1024 * 1024):
            count += len(block)
            if count > limit:
                raise ValueError("Download exceeds expected size")
            output.write(block)


def tag_channel(tag):
    match = re.fullmatch(r"kletka-([A-Za-z0-9._-]+)-[0-9]+", tag or "")
    return match.group(1) if match else None


def update_selection(directory, kind, channel, tag=None):
    root = no_links(directory)
    state_file = no_links(root / STATE / "state.json")
    state = read(state_file) if state_file.is_file() else {}
    if state and state.get("repository") != REPOSITORY:
        raise ValueError("Unexpected repository in the installed ModKit state")
    manifest_path = child(root, MANIFEST)
    manifest = read(manifest_path) if manifest_path.is_file() else {}
    installed = state.get("kind") or manifest.get("DistributionKind")
    selected_kind = kind or installed or "BlueprintBinary"
    if (selected_kind not in ("NativeSdk", "BlueprintBinary")
            or state and selected_kind != state.get("kind")
            or manifest_path.is_file() and selected_kind != manifest.get("DistributionKind")):
        raise ValueError("Use a separate directory for a different distribution kind")
    if tag and (not tag_channel(tag) or channel and tag_channel(tag) != channel):
        raise ValueError("Specify a matching channel and tag, e.g. kletka-beta-test-12345")
    branch = (channel or tag_channel(tag) or tag_channel(state.get("release"))
              or manifest.get("Channel") or tag_channel(manifest.get("Tag")))
    if not branch:
        raise ValueError("Select the release channel explicitly with -Channel beta-test or -Channel public.")
    return selected_kind, branch


def remote_json(url, directory, limit):
    file = directory / (hashlib.sha256(url.encode()).hexdigest() + ".json")
    if not file.exists():
        download(url, file, limit)
    return read(file)


class UnknownInventory(ValueError):
    pass


def main_origin(installed, directory):
    """Match bytes from main history. Never use a local version string to authorize writes."""
    digest = sha(installed)
    history = remote_json(f"https://api.github.com/repos/{REPOSITORY}/commits?sha=main&path={MANIFEST}&per_page=100",
                          directory, 8 * 1024**2)
    for row in history:
        commit = row["sha"]
        if not re.fullmatch("[a-f0-9]{40}", commit):
            raise ValueError("Invalid main commit")
        copy = directory / (commit + ".json")
        download(f"https://raw.githubusercontent.com/{REPOSITORY}/{commit}/{MANIFEST}", copy, 8 * 1024**2)
        if sha(copy) == digest:
            return "main@" + commit, {"kind": "BlueprintBinary", "release_manifest_sha256": digest}
    raise UnknownInventory("The SDK does not match an official release or recent main commit. Keep local edits and install in a separate folder.")


def remote_release(channel, tag, directory, installed=None):
    if not re.fullmatch("[A-Za-z0-9._-]{1,120}", channel):
        raise ValueError("Invalid release channel")
    if tag:
        if not re.fullmatch("[A-Za-z0-9._-]{1,120}", tag):
            raise ValueError("Invalid release tag")
        url = f"https://api.github.com/repos/{REPOSITORY}/releases/tags/{tag}"
    else:
        url = f"https://api.github.com/repos/{REPOSITORY}/releases?per_page=100"
    result = remote_json(url, directory, 8 * 1024**2)
    releases = [result] if tag else result
    for release in releases:
        selected = release.get("tag_name", "")
        if release.get("draft") or tag_channel(selected) != channel or tag and selected != tag:
            continue
        if not re.fullmatch("[A-Za-z0-9._-]{1,120}", selected):
            raise ValueError("Invalid remote tag")
        matching = [a for a in release["assets"] if a["name"] == "modkit-release.json"]
        if len(matching) != 1:
            raise ValueError("Missing release manifest")
        url = f"https://github.com/{REPOSITORY}/releases/download/{selected}/modkit-release.json"
        result = remote_json(url, directory, 2 * 1024**2)
        if (result.get("schema_version") != 2 or result.get("product") != "KLETKA"
                or result.get("repository") != REPOSITORY or result.get("tag") != selected
                or result.get("channel") != channel):
            raise ValueError("Release identity mismatch")
        if not installed or any((a.get("kind"), a.get("release_manifest_sha256")) == installed
                                for a in result["assets"]):
            return result
    if installed:
        raise UnknownInventory("Could not verify this extracted SDK. Pass -InstalledTag with its exact GitHub release tag.")
    raise ValueError("No published ModKit for this channel; choose an available release explicitly")


def release_asset(release, kind):
    candidates = [a for a in release["assets"] if a["kind"] == kind]
    if len(candidates) != 1:
        raise ValueError("Selected distribution is not available")
    return candidates[0]


def fetch_archive(release, asset, temp):
    if (not re.fullmatch(r"[A-Za-z0-9._-]+\.zip", asset["file"])
            or not isinstance(asset["size"], int) or not 0 < asset["size"] < MAX_ARCHIVE):
        raise ValueError("Invalid archive metadata")
    archive = temp / asset["file"]
    download(f"https://github.com/{REPOSITORY}/releases/download/{release['tag']}/{asset['file']}",
             archive, asset["size"])
    return archive


class RemoteBaseZip(io.RawIOBase):
    """Seekable single-window reader for zipfile. Verify the selected files against the SDK catalog."""
    def __init__(self, release, asset):
        self.size = asset["size"]
        if (asset["file"] != OFFLINE or not isinstance(self.size, int) or not 0 < self.size < MAX_ARCHIVE
                or not tag_channel(release["tag"])):
            raise ValueError("Invalid cooking archive identity")
        self.url = allowed_url(f"https://github.com/{REPOSITORY}/releases/download/{release['tag']}/{OFFLINE}")
        self.opener = urllib.request.build_opener(Redirect)
        self.pos = self.start = self.transferred = 0
        self.block = b""

    def seekable(self):
        return True

    def tell(self):
        return self.pos

    def seek(self, offset, whence=0):
        pos = (0, self.pos, self.size)[whence] + offset
        if not 0 <= pos <= self.size:
            raise OSError("Invalid ZIP offset")
        self.pos = pos
        return pos

    def read(self, size=-1):
        count = self.size - self.pos if size < 0 else min(size, self.size - self.pos)
        if count > 16 * 1024**2:
            raise ValueError("Oversized ZIP directory or read")
        if not count:
            return b""
        if not self.start <= self.pos <= self.start + len(self.block) - count:
            # The directory is at EOF. The requested base is contiguous in the sorted ZIP.
            start = min(self.pos, max(0, self.size - 128 * 1024))
            stop = min(self.size, max(start + 2 * 1024**2, self.pos + count))
            req = urllib.request.Request(self.url, headers={"Range": f"bytes={start}-{stop-1}",
                                         "Accept-Encoding": "identity", "User-Agent": "KLETKA-ModKit-Updater/1"})
            with self.opener.open(req, timeout=60) as response:
                if response.status != 206 or response.headers.get("Content-Range") != f"bytes {start}-{stop-1}/{self.size}":
                    raise ValueError("Server did not return the requested bytes. Download " + OFFLINE + " and pass -CookingBaseArchive.")
                block = response.read(stop - start + 1)
                if len(block) != stop - start:
                    raise ValueError("Incomplete cooking archive response")
                self.url = allowed_url(response.geturl())
                self.transferred += len(block)
                self.start, self.block = start, block
        offset = self.pos - self.start
        self.pos += count
        return self.block[offset:offset+count]


def base_catalog(root):
    sdk = read(child(root, MANIFEST))
    expected = [item["Sha256"] for item in sdk["Files"] if item["Path"] == CATALOG]
    path = child(root, CATALOG)
    if not path.is_file() or expected != [sha(path)]:
        raise ValueError("Missing or modified cooking base catalog. Restore or update your ModKit.")
    catalog = read(path)
    if catalog.get("SchemaVersion") != 1:
        raise ValueError("Unsupported cooking base catalog")
    return catalog


def install_bases(root, archive, selection=None):
    """Optional releases stay outside updater ownership. Never replace an existing file."""
    root = no_links(root)
    with locked(root) as folder, tempfile.TemporaryDirectory(dir=folder) as temp:
        if (folder / "pending.json").exists():
            raise ValueError("Interrupted update: run with --recover first")
        catalog = base_catalog(root)
        selected = [b for b in catalog["Bases"] if not selection or b["Release"] == selection]
        if not selected or selection and len(selected) != 1:
            raise ValueError("Unknown cooking base. Run -ListCookingBases and select its exact release.")
        files = {}
        for base in selected:
            prefix = "Releases/" + base["Release"] + "/"
            for entry in base["Files"]:
                name = safe_name(entry["Path"])
                if not name.startswith(prefix) or name in files:
                    raise ValueError("Invalid cooking base path: " + name)
                files[name] = {"size": entry["Size"], "sha256": entry["Sha256"]}
        missing = {}
        for name, expected in files.items():
            current = fingerprint(child(root, name))
            if current is None:
                missing[name] = expected
            elif current != expected:
                raise ValueError("Locally changed cooking base file retained: " + name)
        total = sum(v["size"] for v in missing.values())
        if total > MAX_EXPANDED or shutil.disk_usage(folder).free < total:
            raise ValueError("Insufficient free space or oversized package")
        if missing:
            source = archive()
            with zipfile.ZipFile(source) as package:
                if len({n.casefold() for n in package.namelist()}) != len(package.namelist()):
                    raise ValueError("Duplicate cooking base entries")
                for name, expected in sorted(missing.items()):
                    if name not in package.namelist() or package.getinfo(name).file_size != expected["size"]:
                        raise ValueError("Missing or incorrect cooking base entry: " + name)
                    staged = child(Path(temp), name)
                    staged.parent.mkdir(parents=True, exist_ok=True)
                    with package.open(name) as src, staged.open("xb") as dst:
                        shutil.copyfileobj(src, dst, 1024 * 1024)
                    if fingerprint(staged) != expected:
                        raise ValueError("Cooking base SHA-256 mismatch: " + name)
            # Make receipts visible last. A retry can complete a partial copy after a crash.
            created = []
            try:
                for name in sorted(missing, key=lambda n: n.endswith("/cooking-base.json")):
                    target = child(root, name)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    os.link(child(Path(temp), name), target)
                    created.append(name)
            except Exception:
                for name in reversed(created):
                    target = child(root, name)
                    if target.samefile(child(Path(temp), name)):
                        target.unlink()
                raise
        result = {"verified_bases": len(selected), "added_files": len(missing)}
        if missing and isinstance(source, RemoteBaseZip):
            result["downloaded_bytes"] = source.transferred
        return result


def earlier_release(installed, published):
    """Compare KLETKA versions numerically, including e.g. rc.9 vs rc.10."""
    def version(label):
        match = re.fullmatch(r"([0-9]{1,9})\.([0-9]{1,9})\.([0-9]{1,9})(?:-rc\.([0-9]{1,9}))?", str(label))
        if match:
            a, b, c, rc = match.groups()
            return int(a), int(b), int(c), rc is None, int(rc or 0)
    local, remote = version(installed), version(published)
    return local is not None and remote is not None and remote < local


def compare_release(root, channel, release, asset):
    installed = child(root, MANIFEST)
    if not installed.is_file():
        raise ValueError("Choose an existing ModKit folder with " + MANIFEST)
    if no_links(root / STATE / "pending.json").exists():
        raise ValueError("Interrupted update. Close Unreal Editor and run Update-ModKit.ps1 -Recover.")
    digest = sha(installed)
    local = read(installed).get("ReleaseVersion", "unknown")
    return {"installed_newer": earlier_release(local, asset["release_version"]),
            "kind": asset["kind"], "channel": channel, "tag": release["tag"],
            "installed_version": local,
            "published_version": asset["release_version"], "archive_sha256": asset["sha256"],
            "installed_sha256": digest, "published_sha256": asset["release_manifest_sha256"],
            "current": digest == asset["release_manifest_sha256"]}


def check_update(root, kind=None, channel=None, tag=None):
    root = no_links(root)
    kind, channel = update_selection(root, kind, channel, tag)
    with tempfile.TemporaryDirectory(prefix="kletka-check-") as temp:
        release = remote_release(channel, tag, Path(temp))
        return compare_release(root, channel, release, release_asset(release, kind))


def editor_dialog(message, confirm=False):
    import ctypes
    # This separate process must stay usable after the editor exits. Default to Cancel.
    flags = 0x10000 | (0x01 | 0x100 | 0x30 if confirm else 0x40)
    return ctypes.windll.user32.MessageBoxW(None, message, "KLETKA ModKit", flags) == 1


def editor_update(root, dialog=editor_dialog):
    result = check_update(root)
    title = "{kind}   /   {channel}\nInstalled  {installed_version}\nPublished  {published_version}   ({tag})".format(**result)
    if result["current"]:
        dialog(title + "\n\nYour installed manifest matches this release.")
        return
    if result["installed_newer"]:
        dialog(title + "\n\nYour copy is newer than the latest published archive. Keep your current installation.")
        return
    prompt = (title + "\n\nThe published build differs from your copy in\n" + str(root)
              + "\n\nSave your work and close all Unreal Editor windows normally. "
                "Then click OK to install this release and wait for the completion message before reopening. "
                "Cancel keeps your current copy.")
    while dialog(prompt, confirm=True):
        try:
            editor_closed()
        except ValueError as exc:
            dialog(str(exc) + ". The update has not started.")
            continue
        main(["--directory", str(root), "--kind", result["kind"], "--channel", result["channel"],
              "--tag", result["tag"]], confirmed=result)
        dialog("Installed " + result["tag"] + ". You can reopen the ModKit.")
        return


def main(argv=None, confirmed=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", required=True)
    parser.add_argument("--kind", choices=("BlueprintBinary", "NativeSdk"))
    parser.add_argument("--channel")
    parser.add_argument("--tag")
    parser.add_argument("--installed-tag")
    parser.add_argument("--cooking-base-archive", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="Compare release manifests without installing files")
    mode.add_argument("--rollback", action="store_true")
    mode.add_argument("--recover", action="store_true")
    mode.add_argument("--cooking-base")
    mode.add_argument("--all-cooking-bases", action="store_true")
    mode.add_argument("--list-cooking-bases", action="store_true")
    args = parser.parse_args(argv)
    root = no_links(args.directory)
    if args.check:
        print(json.dumps(check_update(root, args.kind, args.channel, args.tag), ensure_ascii=False, indent=2))
        return
    if args.list_cooking_bases:
        for base in base_catalog(root)["Bases"]:
            receipt = child(root, "Releases/" + base["Release"] + "/cooking-base.json")
            print(base["Platform"], base["Release"], "installed" if receipt.is_file() else "available")
        return
    bases = args.cooking_base or args.all_cooking_bases
    if args.cooking_base_archive and not bases:
        parser.error("Choose --cooking-base RELEASE or --all-cooking-bases with a local archive")
    editor_closed()
    if args.rollback or args.recover:
        result = rollback(root, args.recover)
    else:
        installed_path = child(root, MANIFEST)
        installed = read(installed_path) if installed_path.is_file() else {}
        previous = args.installed_tag or installed.get("Tag")
        kind, channel = update_selection(root, args.kind, args.channel or
                                         (tag_channel(args.installed_tag) if not args.tag else None), args.tag)
        with tempfile.TemporaryDirectory(prefix="kletka-download-") as temporary:
            temp = Path(temporary)

            def original():
                branch = tag_channel(previous) or installed.get("Channel") or channel
                return remote_release(branch, previous, temp, (kind, sha(installed_path)))

            if bases:
                def offline_archive():
                    if args.cooking_base_archive:
                        return args.cooking_base_archive
                    source = original()
                    asset = source.get("cooking_bases", {})
                    if asset.get("file") != OFFLINE:
                        raise ValueError("No cooking base archive was published with this SDK")
                    if args.cooking_base:
                        if sha(child(root, CATALOG)) != release_asset(source, kind).get("cooking_catalog_sha256"):
                            raise ValueError("Installed base catalog differs from the published release")
                        return RemoteBaseZip(source, asset)
                    path = fetch_archive(source, asset, temp)
                    if fingerprint(path) != {"size": asset["size"], "sha256": asset["sha256"]}:
                        raise ValueError("Cooking base archive SHA-256/size mismatch")
                    return path
                result = install_bases(root, offline_archive, args.cooking_base)
            else:
                release = remote_release(channel, args.tag, temp)
                asset = release_asset(release, kind)
                if confirmed and compare_release(root, channel, release, asset) != confirmed:
                    raise ValueError("The installed or published release changed. Check for updates again.")
                if not args.tag and earlier_release(installed.get("ReleaseVersion"), asset.get("release_version")):
                    raise ValueError("Your installed SDK is newer than the published archive. "
                                     "To install an older release intentionally, specify its exact -Tag.")
                prior = None
                if (installed and not no_links(root / STATE / "state.json").exists()
                        and sha(installed_path) != asset["release_manifest_sha256"]):
                    try:
                        source = original()
                        prior = source["tag"], release_asset(source, kind)
                    except (UnknownInventory, urllib.error.HTTPError) as exc:
                        # main may carry a planned tag before its release exists. Only adopt
                        # the installation if its exact manifest bytes occur on official main.
                        if isinstance(exc, urllib.error.HTTPError) and (exc.code != 404 or not previous):
                            raise
                        if args.installed_tag or kind != "BlueprintBinary":
                            raise
                        prior = main_origin(installed_path, temp)
                archive = fetch_archive(release, asset, temp)
                result = install(root, archive, asset, release["tag"], origin=prior, before_commit=editor_closed)
    if not confirmed:
        print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    if sys.argv[1:] == ["--editor"] and os.name == "nt":
        try:
            editor_update(Path(__file__).absolute().parent)
        except Exception as error:
            editor_dialog("ModKit update stopped.\n\n" + str(error))
            sys.exit(1)
    else:
        main()
