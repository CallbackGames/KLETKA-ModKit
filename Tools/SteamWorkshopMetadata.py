# Copyright Callback LLP. All Rights Reserved.
"""Finalize/read back Atlas Workshop metadata through the installed game's Steamworks API.

No SDK DLL or credentials are distributed. Steam must already be running and signed in.
Flat API signatures/callback layouts match Steamworks 1.64 shipped with UE 5.8.
"""
import argparse
from contextlib import contextmanager
import ctypes as c
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time


def tag_selection(requested, catalog):
    allowed = {value.casefold(): value for value in catalog}
    tags = {allowed[value.casefold()] for value in requested if value.casefold() in allowed}
    return tags, sorted({value for value in requested if value.casefold() not in allowed})


def managed_change(current, requested, metadata, key):
    previous = metadata.get(key, [])
    if not isinstance(previous, list) or not all(isinstance(value, str) for value in previous):
        raise ValueError('Invalid Workshop/mod.io ownership metadata: ' + key)
    previous = set(previous)
    add = requested - current
    remove = (previous - requested) & current
    owned = add | (previous & requested)
    return add, remove, owned


def set_managed(metadata, key, values):
    if values:
        metadata[key] = sorted(values)
    else:
        metadata.pop(key, None)


def workshop_media(package, files, cover, gallery):
    """Only allow selected local media, even when reusing a saved publish.json."""
    def checked(relative):
        if (not isinstance(relative, str) or relative not in files or not relative.startswith('Media/')
                or ':' in relative or '\\' in relative or '..' in Path(relative).parts
                or Path(relative).suffix.lower() not in ('.png', '.jpg', '.jpeg', '.gif', '.webp')):
            raise ValueError(f'Invalid Workshop image in the prepared package: {relative}')
        path = (package / relative).resolve(strict=True)
        if not path.is_relative_to(package.resolve() / 'Media') or not path.is_file() or path.stat().st_size == 0:
            raise ValueError(f'Empty or invalid Workshop image: {relative}')
        return str(path)

    if not isinstance(gallery, list):
        raise ValueError('Invalid Workshop gallery in the prepared package.')
    return checked(cover) if cover else '', [checked(path) for path in gallery]


# The bundled Unreal Python has no Pillow. Use Windows' image codecs, one hidden
# process per batch. Only JSON goes over stdin, never splice filenames into code.
_IMAGE_ENCODER = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName PresentationCore
$request = ConvertFrom-Json -InputObject ([Console]::In.ReadToEnd())
function Write-ImageCopy($source, $scale, $path, $jpeg) {
    $image = $source
    if ($scale -lt 1) {
        $transform = [Windows.Media.ScaleTransform]::new($scale, $scale)
        $image = [Windows.Media.Imaging.TransformedBitmap]::new($source, $transform)
    }
    if ($jpeg) {
        $encoder = [Windows.Media.Imaging.JpegBitmapEncoder]::new()
        $encoder.QualityLevel = 90
    } else {
        $encoder = [Windows.Media.Imaging.PngBitmapEncoder]::new()
    }
    $encoder.Frames.Add([Windows.Media.Imaging.BitmapFrame]::Create($image))
    $output = [IO.File]::Create($path)
    try { $encoder.Save($output) } finally { $output.Dispose() }
    return $image
}
foreach ($job in $request.jobs) {
    $stream = $null
    try {
        $stream = [IO.File]::OpenRead($job.source)
        $decoder = [Windows.Media.Imaging.BitmapDecoder]::Create($stream, 'PreservePixelFormat', 'OnDemand')
        $original = $decoder.Frames[0]
        if ([long]$original.PixelWidth * $original.PixelHeight -gt 67108864) { throw 'Image exceeds 64 megapixels.' }
        $image = $original
        if ($job.convert) {
            if ($decoder.Frames.Count -gt 1) { throw 'Compress the animation below 1 MB or use a still image.' }
            $scale = [Math]::Min(1.0, 4096.0 / [Math]::Max($original.PixelWidth, $original.PixelHeight))
            do {
                $image = Write-ImageCopy $original $scale $job.copy $job.jpeg
                $scale *= 0.75
                if ($scale -lt 0.001) { throw 'Could not fit this image under 1 MB.' }
            } while ([IO.FileInfo]::new($job.copy).Length -ge $request.limit)
        }
        if ($job.thumb) {
            $scale = [Math]::Min(112.0 / $image.PixelWidth, 68.0 / $image.PixelHeight)
            $null = Write-ImageCopy $image $scale $job.thumb $false
        }
        [Console]::WriteLine("$($image.PixelWidth)x$($image.PixelHeight)")
    } catch {
        [Console]::WriteLine('Error ' + ($_.Exception.Message -replace '[\r\n]+',' '))
    } finally {
        if ($stream) { $stream.Dispose() }
    }
}
"""


@contextmanager
def prepared_images(paths, *, thumbnails=False):
    """Keep transient upload copies alive through Steam submission and readback only."""
    limit = 1_000_000  # Stay below both 1 MB and 1 MiB.
    with tempfile.TemporaryDirectory(prefix='AtlasWorkshop-') as scratch:
        records, jobs = {}, []
        for index, name in enumerate(dict.fromkeys(paths)):
            path = Path(name)
            size = path.stat().st_size
            convert = size >= limit or path.suffix.lower() == '.webp'
            target = path
            jpeg = path.suffix.lower() in ('.jpg', '.jpeg')
            if convert:
                target = Path(scratch) / str(index) / (path.stem + ('.jpg' if jpeg else '.png'))
                target.parent.mkdir()
            records[name] = dict(path=str(target), size=size, original_size=size)
            if thumbnails or convert:
                thumb = str(Path(scratch) / f'{index}.png') if thumbnails else ''
                jobs.append(dict(source=name, copy=str(target), jpeg=jpeg, convert=convert, thumb=thumb))
        if jobs:
            if os.name != 'nt':
                raise ValueError('Prepare Workshop images on Windows, or provide PNG or JPEG files under 1 MB.')
            shell = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
            try:
                result = subprocess.run([str(shell), '-NoProfile', '-NonInteractive', '-Command', _IMAGE_ENCODER],
                                        input=json.dumps(dict(jobs=jobs, limit=limit)).encode('ascii'),
                                        capture_output=True, timeout=120, creationflags=subprocess.CREATE_NO_WINDOW)
            except subprocess.TimeoutExpired as error:
                raise RuntimeError('Workshop image preparation timed out. Try smaller images.') from error
            lines = result.stdout.decode('utf-8', errors='replace').splitlines()
            if result.returncode or len(lines) != len(jobs):
                raise RuntimeError('Workshop image preparation failed. Check Windows PowerShell and image codecs.')
            for job, line in zip(jobs, lines):
                row = records[job['source']]
                if not re.fullmatch(r'\d+x\d+', line):
                    row['error'] = f"{Path(job['source']).name} could not be prepared. Use PNG or JPEG under 1 MB. {line}"
                    if not thumbnails:
                        raise ValueError(row['error'])
                    continue
                row.update(dimensions=line, size=Path(row['path']).stat().st_size)
                if not 0 < row['size'] < limit:
                    raise ValueError(f"{Path(job['source']).name} must be under 1 MB for Workshop.")
                if thumbnails:
                    row['thumbnail'] = Path(job['thumb']).read_bytes()
        yield records


def write_json_atomic(path, value):
    path = Path(path)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, suffix=".tmp") as pending:
        temp = Path(pending.name)
    try:
        temp.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def matches_target(ref, platform, *, package_level):
    # Historical top-level Workshop references predate Linux support.
    target = ref.get("platformKey", "Win64" if package_level else platform)
    return target in ("", platform)


def bind_manifest(manifest, provider, item):
    """Bind delivery metadata without changing cooked containers or their receipt hash."""
    result = copy.deepcopy(manifest)
    aliases = {'ModIo': {'mod.io','modio','mod_io','mod-io'}, 'SteamWorkshop': {'steamworkshop','steam','workshop'}}[provider]
    package = result['package']
    if len(package['artifacts']) != 1:
        raise ValueError('Store binding requires one cooked artifact.')
    platform, artifact = next(iter(package['artifacts'].items()))
    reference = dict(provider=provider, providerId=str(item), platformKey=platform, bPreferred=True,
                     bApprovedForPublic=False, bSupportsAutoInstall=True)
    for owner in (package, artifact):
        references = owner.get('providerReferences', [])
        for old in references:
            if str(old.get('provider','')).strip().casefold() in aliases and matches_target(old, platform, package_level=owner is package) and str(old.get('providerId','')) != str(item):
                raise ValueError('This manifest already points to another item for the same provider.')
        owner['providerReferences'] = [r for r in references if not (str(r.get('provider','')).strip().casefold() in aliases and matches_target(r, platform, package_level=owner is package))] + [reference]
    artifact.update(provider=provider, providerId=str(item))
    return result


def release_reference(provider, item, platform):
    return dict(provider=provider, providerId=str(item), platformKey=platform,
                bPreferred=provider == 'ModIo', bApprovedForPublic=False, bSupportsAutoInstall=True)


def release_hints(data, provider, item):
    hints = list(data.get('AutomaticReleaseReferences', []))
    if provider == 'ModIo':
        hints += [release_reference(provider, item, target) for target in data.get('SharedModIoPlatforms', [])]
    return hints


def hint_ids(data, provider, item):
    return sorted(f"{hint['platformKey']}:{hint['provider']}:{hint['providerId']}" for hint in release_hints(data, provider, item))


def delivery_manifest(manifest, data, provider, item, *, without_hints=False):
    result = bind_manifest(manifest, provider, item)
    package = result['package']
    targets = set(package.get('releaseArtifactHashes', {})) - set(package['artifacts'])
    refs = package['providerReferences']
    for hint in release_hints(data, provider, item):
        target, store, identity = hint['platformKey'], hint['provider'], str(hint['providerId'])
        if (target not in targets or store not in ('ModIo', 'SteamWorkshop') or not identity.isascii()
                or not identity.isdecimal() or not 0 < int(identity) < 2**64 or hint != release_reference(store, identity, target)):
            raise ValueError('Invalid generated cross-platform store reference.')
        if hint in refs:
            refs.remove(hint)
        if not without_hints:
            refs.append(hint)
    if without_hints:
        package.pop('releaseArtifactHashes', None)
    return result


def bind_bundle(bundle, data, item):
    if data['Provider'] != 'SteamWorkshop' or not item: raise ValueError('A Steam Workshop item is required.')
    path = bundle/'Package/ams_manifest.json'
    if hashlib.sha256(path.read_bytes()).hexdigest() != data['Files']['ams_manifest.json']:
        raise ValueError('Prepared manifest changed before binding the returned item ID.')
    manifest = json.loads(path.read_text(encoding='utf-8-sig'))
    if manifest['contentId'] != data['ContentId']: raise ValueError('Prepared mod identity changed.')
    bound = delivery_manifest(manifest, data, 'SteamWorkshop', item)
    changed = bound != manifest
    if changed:
        temporary = bundle/'bound-manifest.json'
        temporary.write_text(json.dumps(bound,indent=2)+'\n',encoding='utf-8')
        os.replace(temporary,path)
        data['Files']['ams_manifest.json'] = hashlib.sha256(path.read_bytes()).hexdigest()
        temporary = bundle/'bound-publish.json'
        temporary.write_text(json.dumps(data,indent=2)+'\n',encoding='utf-8')
        os.replace(temporary,bundle/'publish.json')
    (bundle/'binding-result.json').write_text(json.dumps(dict(Changed=changed,PublishedFileId=str(item)))+'\n',encoding='utf-8')


def release_fingerprint(bundle, data, provider, item):
    manifest = json.loads((bundle / 'Package/ams_manifest.json').read_text(encoding='utf-8-sig'))
    manifest = delivery_manifest(manifest, data, provider, item, without_hints=True)
    files = dict(data['Files'])
    files['ams_manifest.json'] = hashlib.sha256(json.dumps(manifest, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    return hashlib.sha256(json.dumps(files, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def matches_legacy_workshop_digest(bundle, data, recorded):
    """Prove the old byte-level record before enriching the first multi-platform release."""
    manifest = json.loads((bundle / 'Package/ams_manifest.json').read_text(encoding='utf-8-sig'))
    if not manifest['package'].get('releaseArtifactHashes'):
        return False
    own = next(iter(manifest['package']['artifacts'].values()))
    manifest = delivery_manifest(manifest, data, 'SteamWorkshop', own['providerId'], without_hints=True)
    files = dict(data['Files'])
    for ascii_only in (True, False):
        text = json.dumps(manifest, indent=2, ensure_ascii=ascii_only) + '\n'
        for newline in ('\n', '\r\n'):
            files['ams_manifest.json'] = hashlib.sha256(text.replace('\n', newline).encode()).hexdigest()
            candidate = hashlib.sha256(json.dumps(files, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
            if recorded == candidate:
                return True
    return False


class UpdateResult(c.Structure):
    _fields_ = [('result', c.c_int), ('agreement', c.c_bool), ('item', c.c_uint64)]


class CreateResult(c.Structure):
    _fields_ = [('result', c.c_int), ('item', c.c_uint64), ('agreement', c.c_bool)]


class DependencyResult(c.Structure):
    _fields_ = [('result', c.c_int), ('parent', c.c_uint64), ('child', c.c_uint64)]


class StringArray(c.Structure):
    _fields_ = [('strings', c.POINTER(c.c_char_p)), ('count', c.c_int32)]


class QueryResult(c.Structure):
    _fields_ = [('handle', c.c_uint64), ('result', c.c_int), ('returned', c.c_uint32),
                ('total', c.c_uint32), ('cached', c.c_bool), ('cursor', c.c_char * 256)]


class ItemDetails(c.Structure):
    # SteamUGCDetails_t in the Windows Steamworks 1.64 SDK.
    _fields_ = [
        ('item', c.c_uint64), ('result', c.c_int), ('file_type', c.c_int),
        ('creator_app', c.c_uint32), ('consumer_app', c.c_uint32),
        ('title', c.c_char * 129), ('description', c.c_char * 8000), ('owner', c.c_uint64),
        ('created', c.c_uint32), ('updated', c.c_uint32), ('added', c.c_uint32),
        ('visibility', c.c_int), ('banned', c.c_bool), ('accepted', c.c_bool),
        ('tags_truncated', c.c_bool), ('tags', c.c_char * 1025), ('file', c.c_uint64),
        ('preview_file', c.c_uint64), ('filename', c.c_char * 260), ('file_size', c.c_int32),
        ('preview_size', c.c_int32), ('url', c.c_char * 256), ('up', c.c_uint32),
        ('down', c.c_uint32), ('score', c.c_float), ('children', c.c_uint32), ('total_size', c.c_uint64),
    ]


class Steam:
    def __init__(self, library, app_id):
        self.dll = c.CDLL(str(Path(library).resolve(strict=True)))
        self.functions = {}
        def bind(name, result, *args):
            fn = getattr(self.dll, name); fn.restype = result; fn.argtypes = args
            self.functions[name] = fn
            return fn
        ptr, u64, u32, flag = c.c_void_p, c.c_uint64, c.c_uint32, c.c_bool
        bind('SteamAPI_InitFlat', c.c_int, ptr)
        bind('SteamAPI_Shutdown', None)
        bind('SteamAPI_RunCallbacks', None)
        for name in ('SteamUGC_v021', 'SteamUtils_v010', 'SteamUser_v023'):
            bind('SteamAPI_' + name, ptr)
        bind('SteamAPI_ISteamUser_BLoggedOn', flag, ptr)
        bind('SteamAPI_ISteamUser_GetSteamID', u64, ptr)
        bind('SteamAPI_ISteamUGC_GetQueryUGCResult', flag, ptr, u64, u32, c.POINTER(ItemDetails))
        bind('SteamAPI_ISteamUtils_GetAppID', u32, ptr)
        bind('SteamAPI_ISteamUtils_IsAPICallCompleted', flag, ptr, u64, c.POINTER(flag))
        bind('SteamAPI_ISteamUtils_GetAPICallResult', flag, ptr, u64, ptr, c.c_int, c.c_int, c.POINTER(flag))
        bind('SteamAPI_ISteamUGC_StartItemUpdate', u64, ptr, u32, u64)
        bind('SteamAPI_ISteamUGC_CreateItem', u64, ptr, u32, c.c_int)
        for field in ('Title','Description','Content','Preview'):
            bind('SteamAPI_ISteamUGC_SetItem'+field, flag, ptr, u64, c.c_char_p)
        bind('SteamAPI_ISteamUGC_SetReturnAdditionalPreviews', flag, ptr, u64, flag)
        bind('SteamAPI_ISteamUGC_SetReturnLongDescription', flag, ptr, u64, flag)
        bind('SteamAPI_ISteamUGC_GetQueryUGCNumAdditionalPreviews', u32, ptr, u64, u32)
        bind('SteamAPI_ISteamUGC_GetQueryUGCAdditionalPreview', flag, ptr, u64, u32, u32,
             ptr, u32, ptr, u32, c.POINTER(c.c_int))
        bind('SteamAPI_ISteamUGC_UpdateItemPreviewFile', flag, ptr, u64, u32, c.c_char_p)
        bind('SteamAPI_ISteamUGC_AddItemPreviewFile', flag, ptr, u64, c.c_char_p, c.c_int)
        bind('SteamAPI_ISteamUGC_SetItemVisibility', flag, ptr, u64, c.c_int)
        bind('SteamAPI_ISteamUGC_SetItemMetadata', flag, ptr, u64, c.c_char_p)
        bind('SteamAPI_ISteamUGC_RemoveItemKeyValueTags', flag, ptr, u64, c.c_char_p)
        bind('SteamAPI_ISteamUGC_AddItemKeyValueTag', flag, ptr, u64, c.c_char_p, c.c_char_p)
        bind('SteamAPI_ISteamUGC_SubmitItemUpdate', u64, ptr, u64, c.c_char_p)
        bind('SteamAPI_ISteamUGC_CreateQueryUGCDetailsRequest', u64, ptr, c.POINTER(u64), u32)
        bind('SteamAPI_ISteamUGC_SetReturnMetadata', flag, ptr, u64, flag)
        bind('SteamAPI_ISteamUGC_SetReturnKeyValueTags', flag, ptr, u64, flag)
        bind('SteamAPI_ISteamUGC_GetQueryUGCNumKeyValueTags', u32, ptr, u64, u32)
        bind('SteamAPI_ISteamUGC_GetQueryUGCKeyValueTag', flag, ptr, u64, u32, u32, ptr, u32, ptr, u32)
        bind('SteamAPI_ISteamUGC_SetReturnChildren', flag, ptr, u64, flag)
        bind('SteamAPI_ISteamUGC_GetQueryUGCChildren', flag, ptr, u64, u32, c.POINTER(u64), u32)
        bind('SteamAPI_ISteamUGC_GetQueryUGCNumTags', u32, ptr, u64, u32)
        bind('SteamAPI_ISteamUGC_GetQueryUGCTag', flag, ptr, u64, u32, u32, ptr, u32)
        bind('SteamAPI_ISteamUGC_SetItemTags', flag, ptr, u64, c.POINTER(StringArray), flag)
        for operation in ('AddDependency', 'RemoveDependency'):
            bind('SteamAPI_ISteamUGC_' + operation, u64, ptr, u64, u64)
        bind('SteamAPI_ISteamUGC_GetItemUpdateProgress', c.c_int, ptr, u64, c.POINTER(u64), c.POINTER(u64))
        bind('SteamAPI_ISteamUGC_SetAllowCachedResponse', flag, ptr, u64, u32)
        bind('SteamAPI_ISteamUGC_SendQueryUGCRequest', u64, ptr, u64)
        bind('SteamAPI_ISteamUGC_GetQueryUGCMetadata', flag, ptr, u64, u32, ptr, u32)
        bind('SteamAPI_ISteamUGC_ReleaseQueryUGCRequest', flag, ptr, u64)
        self.previous_env = {key: os.environ.get(key) for key in ('SteamAppId', 'SteamGameId')}
        os.environ.update(SteamAppId=str(app_id), SteamGameId=str(app_id))
        self.initialized = False
        try:
            error = c.create_string_buffer(1024)
            if self.call('InitFlat', error) != 0:
                raise RuntimeError('Start Steam and sign in to the Workshop owner account, then retry. ' + error.value.decode('utf-8', errors='replace'))
            self.initialized = True
            self.ugc = self.call('SteamUGC_v021'); self.utils = self.call('SteamUtils_v010'); user = self.call('SteamUser_v023')
            if not self.ugc or not self.utils or not user or not self.call('ISteamUser_BLoggedOn', user):
                raise RuntimeError('The Steam client has no signed-in Workshop user.')
            if self.call('ISteamUtils_GetAppID', self.utils) != app_id:
                raise RuntimeError('Steam initialized for a different game; no metadata was changed.')
            self.app_id = app_id
            self.user_id = self.call("ISteamUser_GetSteamID", user)
        except Exception:
            self.close()
            raise

    def call(self, name, *args):
        return self.functions['SteamAPI_' + name](*args)

    def close(self):
        if self.initialized:
            self.call('Shutdown'); self.initialized = False
        for key, value in self.previous_env.items():
            if value is None: os.environ.pop(key, None)
            else: os.environ[key] = value

    def wait(self, call, cls, callback, timeout=120, progress=None):
        operation = {3401: 'read Workshop item', 3403: 'create Workshop item', 3404: 'submit Workshop update',
                     3412: 'add Workshop dependency', 3413: 'remove Workshop dependency'}.get(callback, 'Workshop request')
        if not call:
            raise RuntimeError(f'Steam could not start the operation ({operation}).')
        deadline = time.monotonic() + timeout; failed = c.c_bool()
        last_progress = (0, 0)
        while time.monotonic() < deadline:
            self.call('RunCallbacks')
            if self.call('ISteamUtils_IsAPICallCompleted', self.utils, call, c.byref(failed)):
                value = cls()
                if failed.value or not self.call('ISteamUtils_GetAPICallResult', self.utils, call, c.byref(value), c.sizeof(value), callback, c.byref(failed)) or failed.value:
                    raise RuntimeError(f'Steam did not return a result ({operation}). Check the item before retrying.')
                if value.result != 1:
                    reason = {2: 'Steam gave no specific cause.', 3: 'Check the Steam connection.',
                              8: 'Steam rejected a parameter.', 9: 'Check the item and its local files.',
                              10: 'Steam is busy. Retry later.', 15: 'Check the Steam account and game license.',
                              16: 'Steam timed out.', 20: 'Steam is unavailable.',
                              25: 'Check preview sizes and Steam Cloud quota.',
                              33: 'Steam could not lock the item. Retry later.'}.get(value.result, '')
                    raise RuntimeError(f'Steam could not {operation} (EResult={value.result}). {reason}'.rstrip())
                return value
            if progress is not None:
                position = progress()
                if position > last_progress:
                    last_progress = position
                    deadline = time.monotonic() + timeout
            time.sleep(.05)
        if progress is not None:
            raise TimeoutError(f'Workshop upload stalled for {timeout}s at stage {last_progress[0]}, {last_progress[1]} bytes. Retry the same item.')
        raise TimeoutError(f'Steam timed out ({operation}). Check the same item before retrying.')

    def query(self, item):
        return self.inspect_item(item)[0]

    def inspect_item(self, item):
        record = self.item_record(item)
        return record['metadata'], record['visibility']

    def item_record(self, item, *, owner=True, catalog=False, legacy_target=None, gallery=False, listing=False):
        identity = c.c_uint64(item)
        handle = self.call('ISteamUGC_CreateQueryUGCDetailsRequest', self.ugc, c.byref(identity), 1)
        if handle == 2**64-1: raise RuntimeError('Steam could not create the item query.')
        try:
            if not self.call('ISteamUGC_SetReturnMetadata', self.ugc, handle, True) or not self.call('ISteamUGC_SetAllowCachedResponse', self.ugc, handle, 0):
                raise RuntimeError('Steam cannot query fresh item metadata.')
            if catalog and not self.call('ISteamUGC_SetReturnChildren', self.ugc, handle, True):
                raise RuntimeError('Steam cannot query Workshop dependencies.')
            if gallery and not self.call('ISteamUGC_SetReturnAdditionalPreviews', self.ugc, handle, True):
                raise RuntimeError('Steam cannot query Workshop gallery images.')
            if listing and not self.call('ISteamUGC_SetReturnLongDescription', self.ugc, handle, True):
                raise RuntimeError('Steam cannot read the full Workshop description.')
            if legacy_target and not self.call('ISteamUGC_SetReturnKeyValueTags', self.ugc, handle, True):
                raise RuntimeError('Steam cannot query the Workshop content binding.')
            result = self.wait(self.call('ISteamUGC_SendQueryUGCRequest', self.ugc, handle), QueryResult, 3401)
            if result.handle != handle or result.returned != 1: raise RuntimeError('Workshop item is unavailable to this Steam account.')
            details = ItemDetails()
            if not self.call('ISteamUGC_GetQueryUGCResult', self.ugc, handle, 0, c.byref(details)):
                raise RuntimeError('Steam could not read item visibility and ownership.')
            if (details.result != 1 or details.item != item or details.consumer_app != self.app_id
                    or (owner and details.owner != self.user_id)):
                raise ValueError('The selected Workshop item must belong to this game and the signed-in owner.')
            buffer = c.create_string_buffer(5000)
            record = dict(metadata=None, visibility=details.visibility, banned=bool(details.banned),
                          preview_file=details.preview_file, preview_size=details.preview_size)
            if listing:
                if result.cached or details.banned or details.file_type != 0:
                    raise ValueError('Listing updates require a fresh, unrestricted Workshop item.')
                record['description'] = details.description.decode('utf-8', errors='replace')
            if gallery:
                if result.cached:
                    raise ValueError('Steam returned a cached gallery. Retry with a fresh Workshop connection.')
                images = {}
                filename, kind = c.create_string_buffer(1024), c.c_int()
                for index in range(self.call('ISteamUGC_GetQueryUGCNumAdditionalPreviews', self.ugc, handle, 0)):
                    if not self.call('ISteamUGC_GetQueryUGCAdditionalPreview', self.ugc, handle, 0, index,
                                     buffer, len(buffer), filename, len(filename), c.byref(kind)):
                        raise RuntimeError('Steam could not read all existing Workshop images. Retry the same item.')
                    # Preserve absolute indices since videos and other media share this list.
                    if kind.value == 0:  # k_EItemPreviewType_Image
                        images[index] = (filename.value, buffer.value)
                record['images'] = images
            if catalog:
                tags = set()
                for index in range(self.call('ISteamUGC_GetQueryUGCNumTags', self.ugc, handle, 0)):
                    if not self.call('ISteamUGC_GetQueryUGCTag', self.ugc, handle, 0, index, buffer, len(buffer)):
                        raise RuntimeError('Steam could not read all existing tags.')
                    tags.add(buffer.value.decode('utf-8'))
                children = (c.c_uint64 * details.children)()
                if children and not self.call('ISteamUGC_GetQueryUGCChildren', self.ugc, handle, 0, children, len(children)):
                    raise RuntimeError('Steam could not read all existing dependencies.')
                record.update(tags=tags, dependencies={str(value) for value in children})
            buffer.value = b''
            if not self.call('ISteamUGC_GetQueryUGCMetadata', self.ugc, handle, 0, buffer, len(buffer)):
                raise RuntimeError('Steam could not read Workshop metadata. Retry before updating this item.')
            raw = buffer.value
            try:
                metadata = json.loads(raw.decode('utf-8-sig')) if raw else None
            except ValueError as error:
                if not legacy_target:
                    raise ValueError('This Workshop item has non-Atlas metadata. Use Update Existing Release in the wizard to review migration.') from error
                metadata = None
            if not legacy_target or (isinstance(metadata, dict) and 'content_id' in metadata):
                record['metadata'] = metadata
                return record
            # Only a normal, owned Workshop page without an Atlas release can be adopted.
            # A damaged Atlas blob must never bypass version or platform checks.
            if not owner or details.file_type != 0 or details.banned or result.cached:
                raise ValueError('Migration requires a fresh, unrestricted Workshop item owned by this account.')
            if re.search(rb'"(?:atlas_content_id|content_?id|ams_[^"]*)"\s*:', raw, re.I):
                raise ValueError('Incomplete Atlas release metadata. Check the original Workshop binding before updating.')
            key, value = c.create_string_buffer(5000), c.create_string_buffer(5000)
            for index in range(self.call('ISteamUGC_GetQueryUGCNumKeyValueTags', self.ugc, handle, 0)):
                if not self.call('ISteamUGC_GetQueryUGCKeyValueTag', self.ugc, handle, 0, index,
                                 key, len(key), value, len(value)):
                    raise RuntimeError('Steam could not verify the Workshop content binding.')
                if key.value.lower() == b'atlas_content_id' and value.value != legacy_target.encode('utf-8'):
                    raise ValueError('This Workshop item is already bound to another content ID.')
            record.update(legacy=True, title=details.title.decode('utf-8', errors='replace'),
                          updated=details.updated, metadata_hash=hashlib.sha256(raw).hexdigest())
            return record
        finally: self.call('ISteamUGC_ReleaseQueryUGCRequest', self.ugc, handle)

    def create(self):
        return self.wait(self.call('ISteamUGC_CreateItem',self.ugc,self.app_id,0),CreateResult,3403)

    def change_dependency(self, parent, child, add):
        name, callback = ('AddDependency', 3412) if add else ('RemoveDependency', 3413)
        result = self.wait(self.call('ISteamUGC_' + name, self.ugc, parent, child), DependencyResult, callback)
        if (result.parent, result.child) != (parent, child):
            raise RuntimeError('Steam returned a different dependency.')

    def update(self, item, metadata, payload=None):
        handle = self.call('ISteamUGC_StartItemUpdate', self.ugc, self.app_id, item)
        if handle == 2**64-1:
            raise RuntimeError(f'Steam could not start updating Workshop item #{item}.')
        if metadata is None:
            if not payload or set(payload) - {'Description', 'PreviewPath', 'GalleryPaths', 'ImageSlots'}:
                raise ValueError('A listing update may only change the description and images.')
        else:
            if not self.call('ISteamUGC_SetItemMetadata', self.ugc, handle, json.dumps(metadata, separators=(',', ':')).encode('utf-8')):
                raise RuntimeError('Steam rejected the Atlas metadata update.')
            content_id = metadata.get('content_id')
            if not content_id or not self.call('ISteamUGC_RemoveItemKeyValueTags', self.ugc, handle, b'atlas_content_id') or not self.call(
                    'ISteamUGC_AddItemKeyValueTag', self.ugc, handle, b'atlas_content_id', content_id.encode('utf-8')):
                raise RuntimeError('Steam rejected the searchable cross-store content identity. Nothing was submitted.')
        if payload:
            if 'StoreTags' in payload:
                encoded = [tag.encode('utf-8') for tag in payload['StoreTags']]
                values = (c.c_char_p * len(encoded))(*encoded)
                tags = StringArray(values, len(values))
                if not self.call('ISteamUGC_SetItemTags', self.ugc, handle, c.byref(tags), False):
                    raise RuntimeError('Steam rejected the Workshop tags.')
            fields = {key: payload[source] for key, source in
                      [('Title', 'Title'), ('Description', 'Description'), ('Content', 'Package')] if source in payload}
            if payload.get('PreviewPath'): fields['Preview']=payload['PreviewPath']
            for field,value in fields.items():
                if not self.call('ISteamUGC_SetItem'+field,self.ugc,handle,str(value).encode('utf-8')):
                    if field == 'Preview':
                        raise RuntimeError(f'Steam rejected the cover ({Path(value).name}). Nothing was submitted.')
                    raise RuntimeError('Steam rejected the item '+field.lower()+'.')
            slots = payload.get('ImageSlots', [])
            for index, path in enumerate(payload.get('GalleryPaths', [])):
                encoded = path.encode('utf-8')
                if index < len(slots):
                    ok = self.call('ISteamUGC_UpdateItemPreviewFile', self.ugc, handle, slots[index], encoded)
                else:
                    ok = self.call('ISteamUGC_AddItemPreviewFile', self.ugc, handle, encoded, 0)
                if not ok:
                    raise RuntimeError(f'Steam rejected gallery image {index + 1} ({Path(path).name}). Nothing was submitted.')
            if payload.get('SetPrivate') and not self.call('ISteamUGC_SetItemVisibility',self.ugc,handle,2):
                raise RuntimeError('Steam could not set Private visibility. Nothing was submitted.')
        notes = 'Workshop listing' if metadata is None else (payload or {}).get('Changelog') or 'Atlas release metadata'
        def progress():
            processed, total = c.c_uint64(), c.c_uint64()
            stage = self.call('ISteamUGC_GetItemUpdateProgress', self.ugc, handle, c.byref(processed), c.byref(total))
            return stage, processed.value
        try:
            result = self.wait(self.call('ISteamUGC_SubmitItemUpdate', self.ugc, handle, notes.encode('utf-8')), UpdateResult, 3404, progress=progress)
        except (RuntimeError, TimeoutError) as error:
            media = (payload or {}).get('GalleryPaths', [])
            cover = (payload or {}).get('PreviewPath')
            summary = [f'Workshop #{item}', 'release files' if payload and 'Package' in payload else 'page only' if metadata is None else 'release metadata']
            if cover:
                summary.append(f'cover {Path(cover).name}')
            if media:
                summary.append(f'{len(media)} gallery images')
            advice = 'Check the item, then retry without the gallery and update the images separately.' if media else 'Check the item before retrying.'
            raise type(error)(f"{error}\n{' · '.join(summary)}\n{advice}") from error
        if result.item != item: raise RuntimeError('Steam returned a different Workshop item.')
        if result.agreement: raise RuntimeError('Accept the Steam Workshop agreement on the item page, then retry this same bundle.')


def workshop_platform(data):
    platforms = data.get('Platforms', ['windows'])
    if platforms not in (['linux'], ['windows']):
        raise ValueError('Workshop requires one cooked desktop platform per item.')
    return platforms[0]


def verified_dependencies(client, data, platform):
    dependencies = set()
    for identity, child in data.get('StoreDependencies', {}).items():
        record = client.item_record(int(child), owner=False)
        metadata = record['metadata'] or {}
        if (identity.casefold() == data['ContentId'].casefold() or
                str(metadata.get('content_id', '')).casefold() != identity.casefold() or
                metadata.get('ams_platform', 'windows') != platform or record['banned']):
            raise ValueError(f'Workshop dependency {identity} does not match item {child} for {platform}.')
        dependencies.add(str(child))
    return dependencies


def publish_metadata(client, item, expected, data, payload, dependencies, *, before=None):
    desired, skipped = tag_selection(data.get('CreatorTags', []), data.get('CatalogTags', []))
    if not (desired or dependencies or 'ams_managed_tags' in expected or 'ams_managed_dependencies' in expected):
        if payload:
            client.update(item, expected, payload)
        else:
            client.update(item, expected)
        return skipped
    if before is None:
        before = client.item_record(item, catalog=True)
    if (before['metadata'] or {}).get('content_id', data['ContentId']) != data['ContentId']:
        raise ValueError('Workshop item binding changed before upload.')
    added, removed, owned = managed_change(before['tags'], desired, expected, 'ams_managed_tags')
    wanted_tags = (before['tags'] - removed) | added
    payload = dict(payload or {})
    if added or removed:
        payload['StoreTags'] = sorted(wanted_tags)
    set_managed(expected, 'ams_managed_tags', owned)
    if data.get('DependencyWarnings'):
        dependencies.update(before['dependencies'] & set(expected.get('ams_managed_dependencies', [])))
    add, remove, owned = managed_change(before['dependencies'], dependencies, expected, 'ams_managed_dependencies')
    pending = dict(expected)
    set_managed(pending, 'ams_managed_dependencies', owned | remove)
    client.update(item, pending, payload)
    for child in sorted(add):
        client.change_dependency(item, int(child), True)
    for child in sorted(remove):
        client.change_dependency(item, int(child), False)
    current = client.item_record(item, catalog=True)
    if (current['tags'] != wanted_tags or current['dependencies'] != ((before['dependencies'] - remove) | add)):
        raise RuntimeError('Workshop tag or dependency readback differs. Retry the same item.')
    set_managed(expected, 'ams_managed_dependencies', owned)
    if pending != expected:
        client.update(item, expected)
    return skipped


def check_release_bytes(bundle, data, item, previous, expected):
    fingerprint = hashlib.sha256(json.dumps(data['Files'], sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    content = release_fingerprint(bundle, data, 'SteamWorkshop', item)
    hints = hint_ids(data, 'SteamWorkshop', item)
    if previous and previous.get('ams_version') == data['Version']:
        if not set(previous.get('ams_release_hints', [])) <= set(hints):
            raise ValueError('Increment the Workshop version before removing or replacing published cross-platform bindings.')
        recorded = previous.get('ams_payload_sha256')
        same = (recorded == fingerprint or
                (re.fullmatch('[a-f0-9]{64}', str(recorded)) and previous.get('ams_release_content_sha256') == content) or
                matches_legacy_workshop_digest(bundle, data, recorded))
        if not same and (data.get('Visibility') == 'Preserve' or recorded):
            raise ValueError('Increment the version before replacing the bytes of a Workshop release.')
    expected.update(ams_payload_sha256=fingerprint, ams_release_content_sha256=content)
    set_managed(expected, 'ams_release_hints', hints)


def finalize(client, item, content_id, version, check_only=False, platform='windows', data=None, bundle=None):
    current = client.query(item) if item else None
    if current and (not isinstance(current, dict) or current.get('content_id') != content_id):
        raise ValueError('Existing Workshop metadata belongs to another content ID; no update was made.')
    if current and current.get('ams_platform', 'windows') != platform:
        raise ValueError('This Workshop item is for another platform. Use a separate Workshop item.')
    data = data or dict(ContentId=content_id)
    dependencies = verified_dependencies(client, data, platform)
    expected = dict(current or {}, content_id=content_id, ams_version=version)
    if platform != "windows": expected["ams_platform"] = platform
    if item and bundle is not None:
        check_release_bytes(bundle, data, item, current, expected)
    if check_only: return {'Status': 'steam-account-and-target-checked'}
    if not item: raise ValueError('A published Workshop item ID is required.')
    skipped = publish_metadata(client, item, expected, data, None, dependencies)
    if client.query(item) != expected:
        raise RuntimeError('Workshop metadata readback differs. Publication is unconfirmed; retry the same item.')
    return dict(Status='upload-metadata-verified', PublishedFileId=str(item), Metadata=expected, SkippedTags=skipped,
                GameplayAcceptance='requires-fresh-download-and-playtest')


def media_status(before, after, cover, gallery):
    # Steam exposes a cover handle/size and gallery names/URLs, not hashes of the images.
    lines = []
    if cover:
        handle, size = after.get('preview_file'), after.get('preview_size')
        name = Path(cover).name
        if not handle or handle == 2**64 - 1 or size != Path(cover).stat().st_size:
            lines.append(f'Cover {name} was submitted but Steam has not confirmed the expected size. Check the item page.')
        elif handle == before.get('preview_file'):
            lines.append(f'Steam reports the same cover handle after uploading {name}. Check the item page.')
        else:
            lines.append(f'Steam reports a new cover matching the size of {name}.')
    if gallery:
        old, new = list(before['images'].values()), list(after['images'].values())
        if len(new) != max(len(old), len(gallery)):
            lines.append('Workshop gallery count differs after upload. Check the item page before retrying.')
        elif any(previous == current for previous, current, _ in zip(old, new, gallery)):
            lines.append('Steam reports unchanged gallery entries. Check the images on the item page.')
        else:
            lines.append(f'Steam reports {len(new)} gallery images after submitting {len(gallery)}.')
    return lines


def update_listing(client, item, content_id, platform, description, cover, gallery):
    """Edit a verified page without preparing a build or altering its release metadata."""
    if not item or not content_id or platform not in ('windows', 'linux'):
        raise ValueError('Choose an existing Workshop item, mod and platform.')
    if description is not None and (not description.strip() or '\0' in description or len(description.encode('utf-8')) >= 8000):
        raise ValueError('Use a nonempty Workshop description under 8000 UTF-8 bytes.')
    if not (description or cover or gallery):
        raise ValueError('Select a new cover, gallery or description to update.')
    with prepared_images([path for path in [cover, *gallery] if path]) as media:
        cover = media[cover]['path'] if cover else ''
        gallery = [media[path]['path'] for path in gallery]
        before = client.item_record(item, listing=True, gallery=bool(gallery))
        metadata = before['metadata']
        if not isinstance(metadata, dict) or metadata.get('content_id') != content_id:
            raise ValueError('The Workshop item is not bound to this mod. Check its ID or migrate it with Update Existing Release.')
        if metadata.get('ams_platform', 'windows') != platform:
            raise ValueError('The Workshop item is for another platform.')
        payload = dict(PreviewPath=cover, GalleryPaths=gallery, ImageSlots=list(before.get('images', {})))
        if description is not None:
            payload['Description'] = description
        client.update(item, None, payload)
        record = client.item_record(item, listing=True, gallery=bool(gallery))
        if record['metadata'] != metadata or record['visibility'] != before['visibility']:
            raise RuntimeError('Workshop metadata or visibility changed during the page update. Check the item.')
        if description is not None and record['description'].splitlines() != description.splitlines():
            raise RuntimeError('Steam has not confirmed the new description. Check the page before retrying.')
        return dict(Status='workshop-listing-updated', ContentId=content_id, PublishedFileId=str(item),
                    Url='https://steamcommunity.com/sharedfiles/filedetails/?id=' + str(item),
                    Visibility={0: 'Public', 1: 'FriendsOnly', 2: 'Private', 3: 'Unlisted'}.get(record['visibility'], str(record['visibility'])),
                    MediaStatus=media_status(before, record, cover, gallery),
                    ProviderStatus='Steam accepted the page update. Release files and version were left unchanged.')


def upload(client, bundle, data, *, confirm_legacy=None):
    if data.get('Provider') != 'SteamWorkshop': raise ValueError('This is not a Workshop bundle.')
    platform = workshop_platform(data)
    dependencies = verified_dependencies(client, data, platform)
    package=(bundle/'Package').resolve()
    actual={p.relative_to(package).as_posix() for p in package.rglob('*') if p.is_file()}
    if actual != set(data['Files']): raise ValueError('Upload file membership changed. Prepare a new bundle.')
    for relative,expected in data['Files'].items():
        path=(package/relative).resolve(strict=True)
        if not path.is_relative_to(package):
            raise ValueError('Upload path escapes the prepared package: '+relative)
        digest=hashlib.sha256()
        with path.open('rb') as stream:
            for block in iter(lambda:stream.read(1024*1024),b''):digest.update(block)
        if digest.hexdigest()!=expected:
            raise ValueError('Upload file changed: '+relative)
    cover, gallery = workshop_media(package, data['Files'], data.get('Preview'), data.get('Gallery', []))
    with prepared_images([path for path in [cover, *gallery] if path]) as media:
        return _upload_verified(client, bundle, data, platform, dependencies, package,
                                media[cover]['path'] if cover else '', [media[path]['path'] for path in gallery], confirm_legacy)


def _upload_verified(client, bundle, data, platform, dependencies, package, cover, gallery, confirm_legacy):
    target=bundle/'workshop-target.json';pending=bundle/'.steam-create-pending'
    item=int(data.get('ExistingItemId') or 0)
    preserve = data.get('Visibility') == 'Preserve'
    if preserve and not item:
        raise ValueError('Updating a Workshop release requires an existing item ID.')
    created_here = target.is_file()
    new_now = False
    if target.is_file():
        saved=json.loads(target.read_text(encoding='utf-8'))
        if saved['ContentId']!=data['ContentId'] or (item and item!=int(saved['PublishedFileId'])):
            raise ValueError('Stored Workshop item belongs to another target.')
        item=int(saved['PublishedFileId'])
    if not item:
        if pending.exists(): raise RuntimeError('A previous item creation has an unknown outcome. Inspect your Workshop items and use the existing item ID; do not create a duplicate.')
        pending.write_text('Creation started; preserve this marker if Steam returns no item ID.\n',encoding='utf-8')
        created=client.create(); item=int(created.item)
        created_here = True
        new_now = True
        if not item: raise RuntimeError('Steam created no identifiable item. Inspect your Workshop items before retrying.')
        write_json_atomic(target, dict(ContentId=data['ContentId'],PublishedFileId=str(item)))
        pending.unlink()
        if created.agreement: raise RuntimeError('Workshop item '+str(item)+' was created. Accept the Workshop agreement on its page, then retry this same bundle.')
    legacy = None
    query = dict(gallery=True) if gallery else {}
    if preserve and confirm_legacy is not None:
        query.update(catalog=True, legacy_target=data['ContentId'])
    before = client.item_record(item, **query)
    metadata, visibility = before['metadata'], before['visibility']
    if before.get('legacy'):
        if confirm_legacy is None or not confirm_legacy(item, before['title'], data['Title'], data['ContentId'], platform):
            raise ValueError('Workshop migration cancelled. No update was made.')
        legacy = before
    if metadata is None:
        if not created_here and legacy is None:
            raise ValueError('The existing Workshop item has no Atlas ContentId binding.')
    elif not isinstance(metadata, dict) or metadata.get('content_id') != data['ContentId']:
        raise ValueError('The Workshop item belongs to another content ID.')
    if metadata and metadata.get('ams_platform', 'windows') != platform:
        raise ValueError('This Workshop item is for another platform. Use a separate Workshop item.')
    if not preserve and visibility != 2 and not new_now:
        raise ValueError('Use Update Existing Release to update an item that is not private.')
    bind_bundle(bundle,data,item)
    expected=dict(metadata or {}, content_id=data['ContentId'],ams_version=data['Version'])
    expected['ams_platform'] = platform
    check_release_bytes(bundle, data, item, metadata, expected)
    payload = dict(data, SetPrivate=new_now, Package=str(package), PreviewPath=cover,
                   GalleryPaths=gallery, ImageSlots=list(before.get('images', {})))
    if legacy is not None:
        fresh = client.item_record(item, **query)
        if fresh != legacy:
            raise ValueError('Workshop item changed during confirmation. Review the current item and retry.')
    skipped = publish_metadata(client, item, expected, data, payload, dependencies, before=legacy)
    record = client.item_record(item, gallery=True) if gallery else client.item_record(item)
    actual, final_visibility = record['metadata'], record['visibility']
    if actual != expected or final_visibility != (visibility if preserve else 2):
        raise RuntimeError('Workshop release metadata or visibility differs after upload. Inspect the existing item before retrying.')
    result=dict(Status='upload-metadata-verified',ContentId=data['ContentId'],PublishedFileId=str(item),
                Url='https://steamcommunity.com/sharedfiles/filedetails/?id='+str(item),Visibility={0:'Public',1:'FriendsOnly',2:'Private',3:'Unlisted'}.get(final_visibility,str(final_visibility)),
                SkippedTags=skipped, DependencyWarnings=data.get('DependencyWarnings', []),
                MediaStatus=media_status(before, record, cover, gallery),
                ProviderStatus=('Workshop reports this item is banned' if record['banned']
                                else 'Workshop metadata and file submission confirmed'),
                GameplayAcceptance='requires-fresh-download-and-playtest')
    write_json_atomic(bundle/'upload-result.json', result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bundle', required=True, type=Path)
    parser.add_argument('--item-id', default='0')
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--require-private', action='store_true')
    parser.add_argument('--confirm-update', action='store_true')
    parser.add_argument('--bind-package', action='store_true')
    parser.add_argument('--upload', action='store_true')
    args = parser.parse_args()
    if args.upload and (not args.confirm_update or args.check or args.bind_package):
        parser.error('--upload requires --confirm-update and cannot be combined with --check or --bind-package.')
    if not args.check and not args.confirm_update and not args.bind_package: parser.error('Explicit --confirm-update is required.')
    data = json.loads((args.bundle/'publish.json').read_text(encoding='utf-8-sig'))
    if not args.item_id.isascii() or not args.item_id.isdecimal() or int(args.item_id) >= 2**64:
        raise ValueError('Invalid Workshop item ID.')
    if args.bind_package:
        bind_bundle(args.bundle,data,int(args.item_id));return
    dll = Path(data['SteamApiLibrary'])
    if hashlib.sha256(dll.read_bytes()).hexdigest() != data['SteamApiSha256']:
        raise ValueError('The installed Steamworks library changed. Prepare a new upload bundle.')
    client = Steam(dll, int(data['GameId']))
    try:
        if args.upload:
            print(json.dumps(upload(client,args.bundle,data)));return
        if args.require_private and int(args.item_id):
            metadata, visibility = client.inspect_item(int(args.item_id))
            if visibility != 2:
                raise ValueError('Private upload requires a private Workshop item.')
            if metadata is None and data.get('ExistingItemId'):
                raise ValueError('The selected Workshop item has no Atlas ContentId binding.')
        result = finalize(client, int(args.item_id), data['ContentId'], data['Version'], args.check, workshop_platform(data), data, args.bundle)
        if not args.check:
            record = client.item_record(int(args.item_id))
            result.update(ContentId=data['ContentId'], Url='https://steamcommunity.com/sharedfiles/filedetails/?id='+args.item_id,
                          Visibility={0: 'Public', 1: 'FriendsOnly', 2: 'Private', 3: 'Unlisted'}.get(record['visibility'], str(record['visibility'])),
                          DependencyWarnings=data.get('DependencyWarnings', []),
                          ProviderStatus='Workshop reports this item is banned' if record['banned'] else 'Workshop metadata confirmed after SteamCMD submission')
            (args.bundle/'steam-metadata-result.json').write_text(json.dumps(result, indent=2)+'\n', encoding='utf-8')
        print(json.dumps(result))
    finally: client.close()


if __name__ == '__main__': main()
