"""Copy the library database and audio files from the phone into a workspace folder."""

from __future__ import annotations

import errno
import os
import re
import shutil
import sqlite3
from pathlib import Path, PurePosixPath

from . import audio
from .device import DeviceInfo, Source
from .library_db import LibraryDatabase, UnsupportedSchema
from .models import Manifest, Track, TuneLiftError
from .ui import UI

DATABASE = "iTunes_Control/iTunes/MediaLibrary.sqlitedb"
MUSIC_ROOT = "iTunes_Control/Music"
OTHER_FOLDERS = ("Purchases", "Music/Downloads")
SPARE_BYTES = 1 << 30
DEFAULT_ROOT = Path.home() / "Music" / "TuneLift"


class Workspace:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.files = self.root / "files"
        self.artwork = self.root / "artwork"
        self.prepared = self.root / "prepared"
        self.imports = self.root / "imports"
        self.library = self.root / "library"
        self.manifest = self.root / "manifest.json"

    def create(self) -> "Workspace":
        for d in (self.root, self.files, self.library):
            d.mkdir(parents=True, exist_ok=True)
        return self


def default_workspace(info: DeviceInfo) -> Workspace:
    name = re.sub(r"[^\w .'\u2019-]", "_", info.name).strip(" .") or "iPhone"
    # Found by device, so renaming the phone does not start a second copy.
    existing = sorted(DEFAULT_ROOT.glob(f"* {info.udid[-6:]}"))
    return Workspace(existing[0] if existing else DEFAULT_ROOT / f"{name} {info.udid[-6:]}")


async def fetch(source: Source, remote: str, local: Path) -> bool:
    """Copy one file. Returns False if an identical copy is already here."""
    st = await source.stat(remote)
    if st is None or st.is_dir:
        raise FileNotFoundError(remote)
    if local.exists():
        have = local.stat()
        if have.st_size == st.size and abs(have.st_mtime - st.mtime) < 2:
            return False
    local.parent.mkdir(parents=True, exist_ok=True)
    part = local.with_name(local.name + ".part")
    try:
        written = 0
        with part.open("wb") as f:
            async for chunk in source.read(remote):
                f.write(chunk)
                written += len(chunk)
        if written != st.size:
            raise OSError(f"got {written} of {st.size} bytes")
        os.utime(part, (st.mtime, st.mtime))
        os.replace(part, local)
    finally:
        part.unlink(missing_ok=True)
    return True


async def snapshot_database(source: Source, folder: Path) -> Path | None:
    """Copy the database with its write-ahead log, retrying if the phone changes it meanwhile."""
    if await source.stat(DATABASE) is None:
        return None
    folder.mkdir(parents=True, exist_ok=True)
    local = folder / "MediaLibrary.sqlitedb"
    wal = folder / "MediaLibrary.sqlitedb-wal"
    names = (DATABASE, DATABASE + "-wal")
    for _ in range(4):
        # SQLite rebuilds the -shm index from the log, so a stale one is worse than none.
        for old in (local, wal, folder / "MediaLibrary.sqlitedb-shm"):
            old.unlink(missing_ok=True)
        before = [await source.stat(n) for n in names]
        try:
            await fetch(source, DATABASE, local)
            if before[1] is not None:
                await fetch(source, DATABASE + "-wal", wal)
        except OSError:  # changed size mid-copy, or the log was folded in
            continue
        if before == [await source.stat(n) for n in names]:
            return local
    raise TuneLiftError("The phone's music library keeps changing. Close Music on the phone, wait for syncing to finish, and try again.")


async def _audio_files(source: Source) -> list[str]:
    found = []
    folders = [f"{MUSIC_ROOT}/{n}" for n in await source.listdir(MUSIC_ROOT) if not n.startswith(".")]
    for folder in [*folders, *OTHER_FOLDERS]:
        for name in await source.listdir(folder):
            if not name.startswith(".") and PurePosixPath(name).suffix.lower() in audio.AUDIO_SUFFIXES | audio.PROTECTED_SUFFIXES:
                found.append(f"{folder}/{name}")
    return found


async def scan(source: Source, library_folder: Path) -> Manifest:
    """Work out what is on the phone without copying any audio."""
    m = Manifest(source.info.name, source.info.udid, source.info.ios_version)
    database = await snapshot_database(source, library_folder)
    problem = "The phone did not offer its music database." if database is None else ""
    if database:
        try:
            db = LibraryDatabase(database)
            try:
                m.tracks, m.cloud_only, m.not_music = db.tracks()
                m.playlists = db.playlists()
                if lost := db.missing_optional():
                    m.notes.append("This iOS version's database has no readable: " + ", ".join(lost) + ".")
            finally:
                db.close()
        except (UnsupportedSchema, sqlite3.DatabaseError) as e:
            m.tracks, m.playlists, problem = [], [], str(e)
    on_disk = await _audio_files(source)
    if problem:
        m.notes.append(problem + " Falling back to the tags inside each file: playlists, ratings and play counts are not available.")
        m.tracks = [Track(id=f"file:{p}", device_path=p, from_database=False) for p in on_disk]
    else:
        known = {t.device_path.lower() for t in m.tracks}
        m.unlisted = [p for p in on_disk if p.lower() not in known]
    for t in m.tracks:
        if audio.protected_by_name(t.device_path):
            t.status, t.detail = "drm", "protected by FairPlay"
        elif (st := await source.stat(t.device_path)) is None:
            t.status, t.detail = "missing", "listed on the phone, but its file is not there"
        elif st.is_dir:
            t.status, t.detail = "unsupported", "is a folder, not an audio file"
        else:
            t.size = st.size
    return m


def _existing(path: Path) -> Path:
    while not path.exists() and path != path.parent:
        path = path.parent
    return path


def share_space(a: Path, b: Path) -> bool:
    """Whether two paths draw on the same free space. APFS volumes in one container do, despite being separate."""
    a, b = _existing(a), _existing(b)
    return a.stat().st_dev == b.stat().st_dev or shutil.disk_usage(a).total == shutil.disk_usage(b).total


def check_space(ws: Workspace, todo: list[Track], media: Path | None, imported: set[str], songs_only: bool = False) -> None:
    """Stop before copying anything if the disk could fill up, either now or later when Music makes its own copies.

    `media` is Music's media folder, if known. `imported` are songs Music already has.
    """
    songs = sum(t.size for t in todo if not (ws.files / t.device_path).exists())
    free = shutil.disk_usage(ws.root).free
    if songs + SPARE_BYTES > free:
        raise TuneLiftError(f"Not enough disk space: {songs / 1e9:.1f} GB to copy, {free / 1e9:.1f} GB free.", "space-songs")
    if songs_only:
        return
    # Only the files themselves say whether their artwork is embedded, so this is the most it could be.
    artwork = sum(t.size for t in todo if t.artwork_device_path and not (ws.files / t.device_path).exists())
    music = sum(t.size for t in todo if t.id not in imported)
    here = songs + artwork
    if media is None or share_space(ws.root, media):
        here += music
    elif music + SPARE_BYTES > (there := shutil.disk_usage(_existing(media)).free):
        raise TuneLiftError(f"Music's media folder ({media}) may need {music / 1e9:.1f} GB for its own copies of these songs, "
                            f"and has {there / 1e9:.1f} GB free.", "space")
    if here + SPARE_BYTES > free:
        raise TuneLiftError(f"This may need up to {(here + SPARE_BYTES) / 1e9:.1f} GB while it runs, and {free / 1e9:.1f} GB is free. "
                            "That is the most it could need, counting the copies Music makes for itself; it is often less.", "space")


async def _scan_into(source: Source, ws: Workspace, ui: UI, include_unlisted: bool) -> Manifest:
    ws.create()
    ui.info("Reading the phone's music library...")
    m = await scan(source, ws.library)
    if include_unlisted:
        for p in m.unlisted:
            st = await source.stat(p)
            drm = audio.protected_by_name(p)
            m.tracks.append(Track(id=f"file:{p}", device_path=p, from_database=False, size=st.size if st else 0,
                                  status="drm" if drm else "pending", detail="protected by FairPlay" if drm else ""))
        m.unlisted = []
    return m


async def list_songs(source: Source, ws: Workspace, ui: UI, include_unlisted: bool = False) -> Manifest:
    """Record what is on the phone, for an import that copies each song as it goes. Copies no audio."""
    m = await _scan_into(source, ws, ui, include_unlisted)
    try:
        # Some songs only turn out to be unusable once copied. Remember them, rather than copy them every time.
        unusable = {(t.id, t.device_path, t.size): t for t in Manifest.load(ws.manifest).tracks if t.status in ("drm", "unsupported")}
    except TuneLiftError:
        unusable = {}
    for t in m.tracks:
        if t.status == "pending" and (old := unusable.get((t.id, t.device_path, t.size))):
            t.status, t.detail = old.status, old.detail
    m.save(ws.manifest)
    return m


async def pull(source: Source, ws: Workspace, ui: UI, include_unlisted: bool = False, media: Path | None = None,
               imported: set[str] = frozenset(), songs_only: bool = False) -> Manifest:
    m = await _scan_into(source, ws, ui, include_unlisted)
    todo = [t for t in m.tracks if t.status == "pending"]
    check_space(ws, todo, media, imported, songs_only)
    for i, t in enumerate(todo, 1):
        ui.progress(i, len(todo), t.label)
        await pull_song(source, ws, t)
    m.save(ws.manifest)
    return m


async def pull_song(source: Source, ws: Workspace, t: Track) -> None:
    """Copy one song and make it ready to import. `t.status` says how that went."""
    local = ws.files / t.device_path
    try:
        await fetch(source, t.device_path, local)
    except (TuneLiftError, ConnectionError, EOFError):
        raise
    except OSError as e:  # includes AFC errors for a single file
        if e.errno == errno.ENOSPC:
            raise TuneLiftError("This Mac has run out of disk space. Free some up, then carry on from where this stopped.") from e
        t.status, t.detail = "failed", str(e)
        return
    t.status, t.detail = audio.inspect(local)
    t.local_path = str(local.relative_to(ws.root))
    if t.status == "ready":
        audio.fill_from_tags(t, local)
        await _add_artwork(source, ws, t, local)


async def _add_artwork(source: Source, ws: Workspace, t: Track, local: Path) -> None:
    if not t.artwork_device_path or audio.has_artwork(local):
        return
    image = ws.artwork / PurePosixPath(t.artwork_device_path).relative_to("iTunes_Control/iTunes/Artwork/Originals")
    prepared = ws.prepared / t.device_path
    try:
        await fetch(source, t.artwork_device_path, image)
    except (ConnectionError, EOFError):
        raise
    except OSError:
        return
    if audio.copy_with_artwork(local, image, prepared):
        t.local_path = str(prepared.relative_to(ws.root))
