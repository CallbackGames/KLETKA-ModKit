# Copyright Callback LLP. All Rights Reserved.
"""Private mod.io publication. Bearer tokens and Steam tickets stay in process memory."""
import base64
import ctypes
import hashlib
import http.client
import json
import mimetypes
from pathlib import Path
import shutil
import time
from urllib.parse import urlencode
import uuid
import zipfile

from PublishContentMod import contained, digest, read, write
from SteamWorkshopMetadata import delivery_manifest, hint_ids, managed_change, release_fingerprint, set_managed, tag_selection

PART_SIZE = 50 * 1024 * 1024
DIRECT_UPLOAD_LIMIT = 100 * 1024 * 1024


class UnconfirmedResponse(RuntimeError):
    """The provider may have accepted a write even though its reply was lost."""


class StoreError(RuntimeError):
    def __init__(self, status, response, operation=""):
        error = response.get("error", {})
        self.status = status
        self.reference = error.get("error_ref")
        message = error.get("message", "No error message returned")
        hint = {
            15024: "Check the game, item ID, and whether the signed-in account has access to this private mod.",
            11019: "Choose Email, or ask the game administrator to enable Steam under Platform authentication.",
            11074: "Review the Terms of Use and Privacy Policy, then select the agreement checkbox to continue.",
            14037: "Ask the game administrator to enable per-platform files and the selected platform in Platform approvals. Retry to resume the same private item.",
        }.get(self.reference, "")
        where = f" [{operation}]" if operation else ""
        super().__init__(f"mod.io HTTP {status} ({self.reference}){where}: {message} {hint}".rstrip())


class ModIo:
    def __init__(self, settings):
        self.game = int(settings["GameId"])
        self.host = f"g-{self.game}.modapi.io"
        self.key = settings["PublicApiKey"]
        self.token = None

    def request(self, method, path, fields=None, file=None, raw=None, headers=None, *, multipart=False):
        operation = f"{method} {path.partition('?')[0]}"
        # Only replay reads. A timed-out POST may already have created a page or file.
        for delay in ((0, 1, 3) if method == "GET" else (0,)):
            if delay:
                time.sleep(delay)
            try:
                return self._request(method, path, fields, file, raw, headers, multipart=multipart)
            except UnconfirmedResponse as error:
                reason = str(error)
            except (TimeoutError, ConnectionResetError, http.client.RemoteDisconnected, http.client.IncompleteRead):
                reason = "connection interrupted"
        raise UnconfirmedResponse(f"mod.io {reason} [{operation}]. " + (
            "Could not verify the current state. Try again later." if method == "GET" else
            "Update not confirmed. Check the listing before retrying."))

    def _request(self, method, path, fields, file, raw, headers, *, multipart):
        headers = dict(headers or {})
        headers.update({"Accept": "application/json", "User-Agent": "KLETKA ModKit"})
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        else:
            path += ("&" if "?" in path else "?") + urlencode({"api_key": self.key})
        parts = []
        # Edit Mod and Add Modfile require multipart even for a text-only body.
        if file or multipart:
            boundary = uuid.uuid4().hex
            for name, value in (fields or {}).items():
                for entry in value if isinstance(value, (list, tuple)) else (value,):
                    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{entry}\r\n'.encode())
            if file:
                field, source = file
                suffix = source.suffix.lower()
                mime = mimetypes.guess_type("file" + suffix)[0] or "application/octet-stream"
                parts.extend([f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"; filename="upload{suffix}"\r\nContent-Type: {mime}\r\n\r\n'.encode(), source, b'\r\n'])
            parts.append(f'--{boundary}--\r\n'.encode())
            headers["Content-Type"] = "multipart/form-data; boundary=" + boundary
        elif raw is not None:
            parts.append(raw)
        elif fields is not None:
            parts.append(urlencode(fields, doseq=True).encode())
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        if parts or method in ("PUT", "POST"):
            headers["Content-Length"] = str(sum(p.stat().st_size if isinstance(p, Path) else len(p) for p in parts))
        connection = http.client.HTTPSConnection(self.host, timeout=120)
        try:
            connection.putrequest(method, "/v1" + path)
            for name, value in headers.items():
                connection.putheader(name, value)
            connection.endheaders()
            for part in parts:
                if isinstance(part, Path):
                    with part.open("rb") as stream:
                        connection.send(stream)
                else:
                    connection.send(part)
            response = connection.getresponse()
            if response.status in (502, 503, 504):
                raise UnconfirmedResponse(f"HTTP {response.status}")
            content = response.read()
            try:
                result = json.loads(content) if content else {}
            except ValueError:
                raise RuntimeError(f"mod.io HTTP {response.status}: response was not JSON") from None
            if not 200 <= response.status < 300:
                raise StoreError(response.status, result, f"{method} {path.partition('?')[0]}")
            return result
        finally:
            connection.close()

    def authenticate(self, steam, agreed):
        class TicketResult(ctypes.Structure):
            _fields_ = [("result", ctypes.c_int)]
        user = steam.call("SteamUser_v023")
        request = steam.dll.SteamAPI_ISteamUser_RequestEncryptedAppTicket
        request.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int]
        request.restype = ctypes.c_uint64
        get = steam.dll.SteamAPI_ISteamUser_GetEncryptedAppTicket
        get.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(ctypes.c_uint32)]
        get.restype = ctypes.c_bool
        steam.wait(request(user, None, 0), TicketResult, 154)
        size = ctypes.c_uint32()
        buffer = ctypes.create_string_buffer(4096)
        if not get(user, buffer, len(buffer), ctypes.byref(size)) or not 0 < size.value <= len(buffer):
            raise RuntimeError("Steam could not return the encrypted KLETKA ticket.")
        result = self.request("POST", "/external/steamauth", {
            "appdata": base64.b64encode(buffer.raw[:size.value]).decode("ascii"),
            "terms_agreed": "true" if agreed else "false"})
        self.token = result["access_token"]


def bound_archive(bundle, data, item, *, legacy=False):
    package = bundle / "Package"
    manifest = delivery_manifest(read(package / "ams_manifest.json"), data, "ModIo", item, without_hints=legacy)
    prepared = Path(data["Archive"])
    archive = bundle / f"{prepared.stem}-{item}.zip"
    if legacy:
        archive = bundle / f".{prepared.stem}-{item}-legacy.zip"
    temporary = archive.with_suffix(".tmp")
    with zipfile.ZipFile(temporary, "w", allowZip64=True) as result:
        for relative, expected in sorted(data["Files"].items()):
            path = contained(package, relative)
            if digest(path) != expected:
                raise ValueError("Prepared file changed: " + relative)
            info = zipfile.ZipInfo(relative)
            info.compress_type = zipfile.ZIP_DEFLATED
            with result.open(info, "w", force_zip64=True) as dest:
                if relative == "ams_manifest.json":
                    dest.write((json.dumps(manifest, indent=2) + "\n").encode("utf-8"))
                else:
                    with path.open("rb") as src:
                        shutil.copyfileobj(src, dest)
    temporary.replace(archive)
    return archive


def records(client, route, **filters):
    offset = 0
    while True:
        page = client.request("GET", route + "?" + urlencode(dict(filters, _limit=100, _offset=offset)))
        rows = page["data"]
        yield from rows
        offset += len(rows)
        if offset >= page.get("result_total", offset):
            return
        if not rows:
            raise RuntimeError("mod.io returned incomplete pagination for " + route)


def large_upload(client, route, archive, state_path):
    state = read(state_path) if state_path.exists() else {}
    digest_value = digest(archive)
    endpoint = route + "/multipart"
    def save():
        temporary = state_path.with_suffix(".multipart.tmp")
        write(temporary, state)
        temporary.replace(state_path)
    if state.get("sha256") != digest_value or state.get("route", route) != route:
        state = dict(sha256=digest_value, route=route, nonce=uuid.uuid4().hex)
        save()
    session = state.get("upload_id")
    if session:
        try:
            sessions = records(client, endpoint + "/sessions", **{"status-in": "0,1,2,3,4"})
            remote = next((entry for entry in sessions if entry["upload_id"] == session), None)
        except StoreError as error:
            if error.reference != 29017:
                raise
            remote = None
        if remote and remote["status"] == 3:
            return session
        if remote and remote["status"] in (1, 2):
            raise RuntimeError("mod.io is processing this multipart upload. Retry this item after processing.")
        if not remote or remote["status"] == 4:
            state = dict(sha256=digest_value, route=route, nonce=uuid.uuid4().hex)
            save()
            session = None
    if not session:
        session = client.request("POST", endpoint, {"filename": archive.name, "nonce": state["nonce"]})["upload_id"]
        state["upload_id"] = session
        save()
    uid = urlencode({"upload_id": session})
    size = archive.stat().st_size
    parts = {}
    for row in records(client, endpoint, upload_id=session):
        number, length = row["part_number"], row["part_size"]
        if (row.get("upload_id", session) != session or number in parts or not 1 <= number <= (size + PART_SIZE - 1) // PART_SIZE
                or length != min(PART_SIZE, size - (number - 1) * PART_SIZE)):
            raise RuntimeError("mod.io returned an inconsistent multipart part. Inspect the upload before retrying.")
        parts[number] = length
    with archive.open("rb") as stream:
        for start in range(0, size, PART_SIZE):
            if start // PART_SIZE + 1 in parts:
                continue
            stream.seek(start)
            block = stream.read(PART_SIZE)
            client.request("PUT", endpoint + "?" + uid, raw=block, headers={
                "Content-Range": f"bytes {start}-{stream.tell()-1}/{size}",
                "Content-Type": "application/octet-stream",
                "Digest": "sha-256=" + base64.b64encode(hashlib.sha256(block).digest()).decode()})
    client.request("POST", endpoint + "/complete?" + uid)
    return session


def check_target(client, item, content_id, require_private=False):
    if not str(item).isascii() or not str(item).isdigit() or int(item) <= 0:
        raise ValueError("Enter a numeric mod.io item ID.")
    page = f"/games/{client.game}/mods/{item}"
    remote = client.request("GET", page)
    metadata = json.loads(remote.get("metadata_blob") or "{}")
    if (str(remote["id"]) != str(item) or int(remote["game_id"]) != client.game or not isinstance(metadata, dict)
            or str(metadata.get("content_id", "")).casefold() != content_id.casefold()):
        raise ValueError("The mod.io page is not bound to this ContentId and game. No existing item was overwritten.")
    initial_visibility = int(remote["visible"])
    if require_private and initial_visibility != 0:
        raise ValueError("The selected mod.io item is public. Private publishing requires a hidden item.")
    return initial_visibility


def sync_catalog(client, page, data, remote, metadata):
    desired, skipped = set(), []
    tag_key, dep_key = "ams_managed_tags", "ams_managed_dependencies"
    if data.get("CreatorTags") or metadata.get(tag_key):
        groups = list(records(client, f"/games/{client.game}/tags"))
        allowed = {tag for group in groups if not (group.get("locked") or group.get("hidden")) for tag in group["tags"]}
        desired, skipped = tag_selection(data.get("CreatorTags", []), allowed)
        # A category can become admin-only after the initial publication.
        set_managed(metadata, tag_key, set(metadata.get(tag_key, [])) & allowed)
        current = {row["name"] for row in remote["tags"]}
        for group in groups:
            if group.get("type") == "dropdown":
                choices = set(group["tags"]) & (desired | (current - set(metadata.get(tag_key, []))))
                if len(choices) > 1:
                    raise ValueError(f"mod.io tag group {group['name']} allows one selection; resolve: " + ", ".join(sorted(choices)))
    else:
        current = set()
    targets = set(data.get("StoreDependencies", {}).values())
    def dependencies():
        return {str(entry["mod_id"]) for entry in records(client, page + "/dependencies", recursive="false")}
    existing = dependencies() if targets or metadata.get(dep_key) else set()
    if data.get("DependencyWarnings"):
        targets.update(existing & set(metadata.get(dep_key, [])))
    changes = [(tag_key, "tags", current, desired), (dep_key, "dependencies", existing, targets)]
    pending = dict(metadata)
    operations = []
    for key, field, original, requested in changes:
        add, remove, owned = managed_change(original, requested, metadata, key)
        set_managed(pending, key, owned | remove)
        set_managed(metadata, key, owned)
        if add or remove:
            operations.append((field, add, remove, (original - remove) | add))
    if operations:
        client.request("POST", page, {"metadata_blob": json.dumps(pending, separators=(",", ":"))}, multipart=True)
        for field, add, remove, wanted in operations:
            for method, values in (("DELETE", remove), ("POST", add)):
                ordered = sorted(values)
                for start in range(0, len(ordered), 5):
                    client.request(method, page + "/" + field, {field + "[]": ordered[start:start+5]})
            observed = dependencies() if field == "dependencies" else {row["name"] for row in client.request("GET", page)["tags"]}
            if wanted != observed:
                raise RuntimeError("mod.io " + field + " readback differs; retry this item.")
    return skipped


def publish(client, bundle, data, multipart_state):
    target_platforms = data.get("Platforms", ["windows"])
    if target_platforms not in (["windows"], ["linux"]):
        raise ValueError("Choose one verified desktop platform per mod.io file.")
    platform = target_platforms[0]
    route = f"/games/{client.game}/mods"
    item = data["ExistingItemId"]
    preserve = data.get("Visibility") == "Preserve"
    if preserve and not item:
        raise ValueError("An existing mod.io item ID is required to update a release.")
    target = bundle / "modio-target.json"
    pending = bundle / ".modio-create-pending"
    if target.is_file():
        saved = read(target)
        if saved["ContentId"] != data["ContentId"] or (item and item != str(saved["Id"])):
            raise ValueError("Saved mod.io target differs from this release.")
        item = str(saved["Id"])
    profile = {"name": data["Title"], "summary": data["Summary"], "description": data["Description"],
               "metadata_blob": data["MetadataBlob"]}
    logo = contained(bundle / "Package", data["Preview"])
    for identity, child in data.get("StoreDependencies", {}).items():
        if identity.casefold() == data["ContentId"].casefold():
            raise ValueError("A mod.io item cannot depend on itself.")
        check_target(client, child, identity)
    created_now = not item
    if created_now:
        if pending.exists():
            raise RuntimeError("A previous creation has an unknown outcome. Inspect your mod.io creator dashboard and enter the returned ID before retrying.")
        pending.touch(exist_ok=False)
        try:
            created = client.request("POST", route, dict(profile, visible=0), ("logo", logo))
        except StoreError as error:
            if error.status in (400, 401, 403, 422):
                pending.unlink()
            raise
        item = str(int(created["id"]))
        write(target, {"ContentId": data["ContentId"], "Id": item})
        pending.unlink()
    page = route + "/" + item
    initial_visibility = check_target(client, item, data["ContentId"], require_private=not preserve)
    remote = client.request("GET", page)
    previous_metadata = json.loads(remote["metadata_blob"])
    archive = bound_archive(bundle, data, item)
    with archive.open("rb") as stream:
        md5 = hashlib.file_digest(stream, "md5").hexdigest()
    files = page + "/files"
    def platforms(record):
        return {entry["platform"] for entry in record.get("platforms", [])}

    def matching_files():
        return sorted((f for f in records(client, files, version=data["Version"])
                       if f.get("version") == data["Version"]
                       and (platform in platforms(f) or (platform == "windows" and not platforms(f)))),
                      key=lambda f: f["id"], reverse=True)

    matches = matching_files()
    exact = [f for f in matches if f["filehash"]["md5"].lower() == md5]
    key = "ams_file_" + platform
    invariant = release_fingerprint(bundle, data, "ModIo", item)
    prior = previous_metadata.get(key, {})
    hints = hint_ids(data, "ModIo", item)
    if matches and prior.get("version") == data["Version"] and not set(prior.get("hints", [])) <= set(hints):
        raise ValueError("Increment the mod.io version before removing or replacing published cross-platform bindings.")
    if matches and not exact:
        latest = matches[0]
        same = (prior.get("content") == invariant and latest["id"] == prior.get("id")
                and latest["filehash"]["md5"].lower() == prior.get("md5"))
        if not same and not prior and read(bundle / "Package/ams_manifest.json")["package"].get("releaseArtifactHashes"):
            original = bound_archive(bundle, data, item, legacy=True)
            try:
                with original.open("rb") as stream:
                    same = hashlib.file_digest(stream, "md5").hexdigest() == latest["filehash"]["md5"].lower()
            finally:
                original.unlink()
        if not same:
            raise ValueError("This version already exists with different bytes. Increment the version in the wizard.")
    if exact:
        file_id = max(f["id"] for f in exact)
    else:
        fields = {"version": data["Version"], "active": "true", "filehash": md5, "platforms[]": platform}
        if data["Changelog"]:
            fields["changelog"] = data["Changelog"]
        large = archive.stat().st_size > DIRECT_UPLOAD_LIMIT
        if large:
            fields["upload_id"] = large_upload(client, files, archive, multipart_state)
        try:
            uploaded = (client.request("POST", files, fields, multipart=True) if large else
                        client.request("POST", files, fields, ("filedata", archive)))
            file_id = uploaded["id"]
        except UnconfirmedResponse:
            # The files index may lag the write. Still require the individual file readback below.
            for delay in (1, 3, 5):
                time.sleep(delay)
                found = next((f for f in matching_files() if f["filehash"]["md5"].lower() == md5), None)
                if found:
                    file_id = found["id"]
                    break
            else:
                raise
    details = client.request("GET", files + "/" + str(file_id))
    if (details["mod_id"] != int(item) or details["version"] != data["Version"] or
            (platform not in platforms(details) and (platform != "windows" or platforms(details))) or
            details["filehash"]["md5"].lower() != md5 or details["filesize"] != archive.stat().st_size):
        raise ValueError("mod.io file readback differs from the uploaded archive.")
    remote = client.request("GET", page)
    metadata = dict(json.loads(remote["metadata_blob"]), **json.loads(data["MetadataBlob"]))
    metadata[key] = dict(id=file_id, md5=md5, content=invariant, version=data["Version"], hints=hints)
    skipped = sync_catalog(client, page, data, remote, metadata)
    profile["metadata_blob"] = json.dumps(metadata, separators=(",", ":"))
    try:
        client.request("POST", page, profile, multipart=True)
    except UnconfirmedResponse:
        observed = client.request("GET", page)
        if (int(observed["visible"]) != initial_visibility or json.loads(observed["metadata_blob"]) != metadata
                or any(observed.get(k) != profile[k] for k in ("name", "summary", "description"))):
            raise
    media_warning = None
    if not created_now:
        try:
            client.request("POST", page + "/media", file=("logo", logo))
        except UnconfirmedResponse as error:
            media_warning = f"Logo update unconfirmed. Check the preview on mod.io. {error}"
    remote = client.request("GET", page)
    if int(remote["visible"]) != initial_visibility or json.loads(remote["metadata_blob"]) != metadata:
        raise ValueError("mod.io visibility or release metadata did not match after upload.")
    receipt = dict(Status="file-verified" if preserve else "private-file-verified", ContentId=data["ContentId"], PublishedFileId=item,
                   ModFileId=file_id, Url=remote["profile_url"], Visibility="Public" if initial_visibility else "Private",
                   Archive=archive.name, ArchiveSha256=digest(archive), Platforms=details.get("platforms", []),
                   SkippedTags=skipped, DependencyWarnings=data.get("DependencyWarnings", []))
    target = next((entry for entry in receipt["Platforms"] if entry["platform"] == platform), {})
    approval = {0: "pending approval", 1: "approved", 2: "denied", 3: "targeted"}.get(target.get("status"), "approval status unavailable")
    live = next((entry.get("modfile_live") for entry in remote.get("platforms", []) if entry["platform"] == platform), None)
    availability = "live" if live == file_id else ("not live" if live is not None else "live status unavailable")
    statuses = [f"{platform}: {approval}, {availability}"]
    if "status" in remote:
        moderation = {0: "not accepted", 1: "accepted", 3: "deleted"}.get(remote["status"], str(remote["status"]))
        statuses.append("page " + moderation)
    if "virus_status" in details:
        scan = {0: "not scanned", 1: "complete", 2: "in progress", 3: "file too large", 4: "file missing",
                5: "error"}.get(details["virus_status"], str(details["virus_status"]))
        statuses.append("file scan " + scan)
    if details.get("virus_positive"):
        statuses.append("file flagged by mod.io")
    receipt["ProviderStatus"] = ", ".join(statuses)
    if media_warning:
        receipt["MediaStatus"] = [media_warning]
    write(bundle / "upload-result.json", receipt)
    return receipt
