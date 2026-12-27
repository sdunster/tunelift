"""Plan an import, carry it out, check it, and be able to take it back."""

from __future__ import annotations

import json
import os
import shutil
import threading
import unicodedata
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import audio
from .models import Manifest, Playlist, Track, TuneLiftError
from .musicapp import RS, US, ExistingTrack, ImportedState, LibraryInfo, MusicApp, same_path
from .pull import Workspace, pull_song, share_space
from .ui import UI

BATCH = 20
SPARE_BYTES = 1 << 30
COPY_SETTING = "Settings > Files > 'Copy files to Music Media folder when adding to library'"


@dataclass
class Session:
    """One import. The journal is append-only and written as each change is made."""

    folder: Path

    @property
    def journal(self) -> Path:
        return self.folder / "journal.log"

    @property
    def details(self) -> dict:
        return json.loads((self.folder / "session.json").read_text(encoding="utf-8"))

    def events(self) -> list[list[str]]:
        if not self.journal.exists():
            return []
        # Not splitlines(): titles inside warnings may contain exotic separators.
        lines = self.journal.read_text(encoding="utf-8", errors="replace").split("\n")
        return [e for e in (line.split(US) for line in lines) if len(e) >= 3]

    def state(self) -> dict[str, dict[str, str]]:
        s: dict[str, dict[str, str]] = {k: {} for k in ("added", "done", "failed", "playlist-added", "playlist-done")}
        gone = set()
        for kind, key, value, *_ in self.events():
            if kind in s:
                s[kind][key] = value
            elif kind == "removed":
                gone.add(value)
        return {k: v if k == "failed" else {i: p for i, p in v.items() if p not in gone} for k, v in s.items()}


def sessions(ws: Workspace) -> list[Session]:
    if not ws.imports.is_dir():
        return []
    return [Session(p.parent) for p in sorted(ws.imports.glob("*/session.json"))]


def imported_ids(ws: Workspace) -> set[str]:
    """Songs that an import from this workspace added to any library."""
    return {i for s in sessions(ws) for i in s.state()["added"]}


@dataclass
class Plan:
    library: LibraryInfo
    add: list[Track] = field(default_factory=list)
    finish: list[tuple[Track, str]] = field(default_factory=list)  # added earlier, details incomplete
    have: dict[str, str] = field(default_factory=dict)  # phone id -> Music persistent id
    already_imported: int = 0
    duplicates: int = 0
    blocked: list[Track] = field(default_factory=list)
    changed: list[Track] = field(default_factory=list)
    playlists: list[Playlist] = field(default_factory=list)
    playlist_pids: dict[str, str] = field(default_factory=dict)
    partial_playlists: list[str] = field(default_factory=list)
    empty_playlists: int = 0
    same_name: list[str] = field(default_factory=list)

    @property
    def bytes(self) -> int:
        return sum(t.size for t in self.add)

    @property
    def has_work(self) -> bool:
        return bool(self.add or self.finish or self.playlists)


def _norm(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).casefold().split())


class _Twins:
    """Finds songs a library already has, by title, artist, album and length."""

    def __init__(self, lib: LibraryInfo):
        self.index = defaultdict(list)
        for e in lib.tracks:
            self.index[(_norm(e.title), _norm(e.artist), _norm(e.album))].append(e)

    def find(self, t: Track) -> ExistingTrack | None:
        # An untitled track would match every other untitled track, so never treat it as a duplicate.
        if not t.title:
            return None
        return next((e for e in self.index[(_norm(t.title), _norm(t.artist), _norm(t.album))]
                     if abs(e.seconds - t.duration_ms / 1000) <= 2), None)


def build_plan(ws: Workspace, m: Manifest, lib: LibraryInfo, from_phone: bool = False) -> Plan:
    """`from_phone` plans an import that copies each song as it goes, so songs need not be on this Mac yet."""
    plan = Plan(lib)
    in_library = {t.pid for t in lib.tracks}
    added: dict[str, str] = {}
    done: set[str] = set()
    made: dict[str, str] = {}
    made_done: set[str] = set()
    for s in sessions(ws):
        if not same_path(Path(s.details["library_path"]), lib.path):
            continue
        st = s.state()
        added |= st["added"]
        done |= set(st["done"].values())
        made |= st["playlist-added"]
        made_done |= set(st["playlist-done"].values())

    twins = _Twins(lib)
    for t in m.tracks:
        if t.status not in (("ready", "pending", "failed") if from_phone else ("ready", "pending")):
            plan.blocked.append(t)
            continue
        pid = added.get(t.id)
        if pid in in_library:
            plan.have[t.id] = pid
            if pid in done:
                plan.already_imported += 1
            else:
                plan.finish.append((t, pid))
            continue
        if twin := twins.find(t):
            plan.have[t.id] = twin.pid
            plan.duplicates += 1
            continue
        local = ws.root / t.local_path
        if not from_phone and (not t.local_path or not local.is_file() or not local.stat().st_size):
            plan.changed.append(t)
            continue
        plan.add.append(t)
    # Music sets "date added" itself, so keep at least the order.
    plan.add.sort(key=lambda t: (t.added_at or 0, t.album, t.disc_number, t.track_number))

    usable = set(plan.have) | {t.id for t in plan.add}
    by_id = {p.id: p for p in m.playlists}
    wanted: dict[str, Playlist] = {}
    # Playlists this tool made are recognised by ID below; any other of the same name is the owner's.
    taken = {_norm(n) for n in lib.playlist_names}
    for p in m.playlists:
        if p.is_folder:
            continue
        if p.id not in made and _norm(p.name) in taken:
            plan.same_name.append(p.name)
            continue
        if not any(i in usable for i in p.track_ids):
            plan.empty_playlists += 1
            continue
        chain = [p]
        while (parent := by_id.get(chain[-1].parent_id)) and parent not in chain:
            chain.append(parent)
        for x in reversed(chain):  # folders before what they contain
            wanted.setdefault(x.id, x)
    for p in wanted.values():
        pid = made.get(p.id)
        exists = pid in lib.playlist_sizes
        # Deleting songs in Music leaves the playlists we made behind, empty. Make those again, but never
        # one that still has songs, since the owner may have changed it.
        if exists and pid in made_done and (p.is_folder or lib.playlist_sizes[pid]):
            plan.playlist_pids[p.id] = pid
        else:
            if exists:
                plan.partial_playlists.append(pid)
            plan.playlists.append(p)
    return plan


def _clean(text: str) -> str:
    return text.replace(US, " ").replace(RS, " ").replace("\0", "")


def _date(ts: float) -> str:
    d = datetime.fromtimestamp(ts)
    return f"{d.year}-{d.month}-{d.day}-{d.hour * 3600 + d.minute * 60 + d.second}"


def fields_for(t: Track) -> list[str]:
    """Key/value pairs for add.applescript. Anything the phone did not know is left out, so a file's own tag survives."""
    pairs = [
        ("name", t.title), ("artist", t.artist), ("album", t.album), ("album artist", t.album_artist),
        ("composer", t.composer), ("genre", t.genre),
        ("sort name", t.sort_title if t.sort_title != t.title else ""),
        ("sort artist", t.sort_artist if t.sort_artist != t.artist else ""),
        ("sort album", t.sort_album if t.sort_album != t.album else ""),
        ("sort album artist", t.sort_album_artist if t.sort_album_artist != t.album_artist else ""),
        ("sort composer", t.sort_composer if t.sort_composer != t.composer else ""),
        ("comment", t.comment), ("grouping", t.grouping), ("lyrics", t.lyrics),
        ("work", t.work), ("movement", t.movement), ("movement count", t.movement_count),
        ("movement number", t.movement_number), ("year", t.year),
        ("track count", t.track_count), ("track number", t.track_number),
        ("disc count", t.disc_count), ("disc number", t.disc_number), ("bpm", t.bpm),
        ("compilation", t.compilation), ("rating", t.rating), ("favorited", t.favorited),
        ("played count", t.play_count), ("skipped count", t.skip_count),
        ("played date", _date(t.played_at) if t.played_at else ""),
        ("skipped date", _date(t.skipped_at) if t.skipped_at else ""),
        ("start ms", t.start_ms),
        ("finish ms", t.stop_ms if t.stop_ms > t.start_ms and t.stop_ms < t.duration_ms - 500 else 0),
        ("disabled", t.disabled),
    ]
    return [x for k, v in pairs if v for x in (k, _clean(str(v)))]


def describe_library(lib: LibraryInfo, ui: UI) -> None:
    ui.info(f"\nAdding to this Music library:\n"
            f"  Library:      {lib.path}\n"
            f"  Media folder: {lib.media_folder or 'unknown'}\n"
            f"  Contains:     {lib.track_count} tracks, {lib.playlist_count} playlists")
    if lib.cloud_synced:
        ui.warn(f"{lib.cloud_synced} tracks here are synced through iCloud. If Sync Library is on, imported songs "
                "will be uploaded and appear on this account's other devices too.")


def _same_library(music: MusicApp, expected: LibraryInfo) -> LibraryInfo:
    now = music.library()
    if now.persistent_id != expected.persistent_id or not same_path(now.path, expected.path):
        raise TuneLiftError("Music reopened with a different library. Nothing was imported.")
    if now.track_count != expected.track_count:
        raise TuneLiftError(f"The library changed from {expected.track_count} to {now.track_count} tracks while it was being backed up. "
                            "Nothing was imported. Run the import again.")
    return now


@contextmanager
def _song_progress(s: Session, jobs: list[Track], ui: UI):
    """Report each song as the journal records it. Music is handed songs in batches, which is too coarse to show."""
    labels = {t.id: t.label for t in jobs}
    shown = 0

    def report() -> None:
        nonlocal shown
        finished = list(dict.fromkeys(e[1] for e in s.events() if e[0] in ("done", "failed") and e[1] in labels))
        if len(finished) > shown:
            shown = len(finished)
            ui.progress(shown, len(labels), labels[finished[-1]])

    def poll() -> None:
        while not stop.wait(0.3):
            report()

    stop = threading.Event()
    thread = threading.Thread(target=poll, daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join()
        report()


def _add(music: MusicApp, s: Session, library_id: str, jobs: list[tuple[str, str, Track]]) -> None:
    batch = s.folder / "batch.txt"
    batch.write_text(RS.join(US.join([t.id, action, target, *fields_for(t)]) for action, target, t in jobs), encoding="utf-8")
    try:
        music.add(library_id, batch, s.journal)
    finally:
        batch.unlink(missing_ok=True)


def _begin(ws: Workspace, m: Manifest, plan: Plan, music: MusicApp, ui: UI, extra: int = 0) -> Session:
    """Check there is room, back up the library and start a journal. `extra` is space needed in the workspace."""
    lib = plan.library
    if not lib.path or not lib.path.is_dir():
        raise TuneLiftError("Could not work out where the open Music library is stored, so it cannot be backed up. Stopping.")
    space = lib.media_folder if lib.media_folder and lib.media_folder.is_dir() else lib.path
    need = plan.bytes + (extra if share_space(ws.root, space) else 0)
    if need + SPARE_BYTES > shutil.disk_usage(space).free:
        raise TuneLiftError(f"Not enough disk space for {need / 1e9:.1f} GB of music in {space}.")
    if extra + SPARE_BYTES > shutil.disk_usage(ws.root).free:
        raise TuneLiftError(f"Not enough disk space in {ws.root}.")

    describe_library(lib, ui)
    music.expected = lib.path

    s = Session(ws.imports / datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
    s.folder.mkdir(parents=True)
    ui.info("Closing Music and backing up its library...")
    music.quit()
    backup = music.backup(lib.path, s.folder / "backup")
    ui.info(f"Backup: {backup}")
    music.launch()
    _same_library(music, lib)
    (s.folder / "session.json").write_text(json.dumps({
        "library_id": lib.persistent_id, "library_path": str(lib.path), "backup": str(backup),
        "tracks_before": lib.track_count, "device": m.device_name, "started": datetime.now().isoformat(),
    }, indent=1), encoding="utf-8")
    return s


def run_import(ws: Workspace, m: Manifest, plan: Plan, music: MusicApp, ui: UI) -> Session:
    s, lib = _begin(ws, m, plan, music, ui), plan.library
    with _song_progress(s, [t for t, _ in plan.finish] + plan.add, ui):
        if plan.finish:
            _add(music, s, lib.persistent_id, [("update", pid, t) for t, pid in plan.finish])
        if plan.add:
            t = plan.add[0]
            ui.info(f"Trying one song first: {t.label}")
            _add(music, s, lib.persistent_id, [("add", str(ws.root / t.local_path), t)])
            if _inside(ws, _check_first(t, music, s).location):
                ui.warn(f"Music is not copying songs into its media folder; it will play them from {ws.root}, so that folder "
                        f"must never be deleted. To change this, turn on {COPY_SETTING}.")
        rest = plan.add[1:]
        for start in range(0, len(rest), BATCH):
            part = rest[start:start + BATCH]
            _add(music, s, lib.persistent_id, [("add", str(ws.root / t.local_path), t) for t in part])
    _add_playlists(plan, music, s, ui)
    return s


async def run_import_from_phone(ws: Workspace, m: Manifest, plan: Plan, music: MusicApp, ui: UI, connect) -> Session:
    """Copy, import and delete one song at a time, so the songs are never all on this Mac twice.

    `connect` opens the phone. It is called after Music has reopened, because Music can refuse to reopen its
    library while a phone is plugged in, so the phone may have to be unplugged until then.
    """
    # The song, a copy with artwork, and room for one more that could not be deleted.
    s = _begin(ws, m, plan, music, ui, extra=3 * max((t.size for t in plan.add), default=0))
    lib, twins, total = plan.library, _Twins(plan.library), len(plan.finish) + len(plan.add)
    if plan.finish:
        with _song_progress(s, [t for t, _ in plan.finish], ui):
            _add(music, s, lib.persistent_id, [("update", pid, t) for t, pid in plan.finish])
    first = True
    try:
        if plan.add:
            async with connect() as source:
                for i, t in enumerate(plan.add, len(plan.finish) + 1):
                    ui.progress(i, total, t.label)
                    await pull_song(source, ws, t)
                    if t.status != "ready":
                        ui.warn(f"{t.label}: {t.detail}")
                        _delete_copies(ws, t, s)
                        continue
                    if twins.find(t):  # only its tags, now readable, gave it away
                        _delete_copies(ws, t, s)
                        continue
                    _add(music, s, lib.persistent_id, [("add", str(ws.root / t.local_path), t)])
                    if first:
                        got = _check_first(t, music, s)
                        first = False
                    else:
                        pid = s.state()["added"].get(t.id)
                        if not pid:  # refused; verify() reports why
                            _delete_copies(ws, t, s)
                            continue
                        got = music.inspect([pid])[pid]
                    if _inside(ws, got.location):
                        if music.remove(lib.persistent_id, s.journal, "track", [s.state()["added"][t.id]]):
                            _delete_copies(ws, t, s)
                        raise TuneLiftError(
                            "Music is set to play songs from where they are instead of copying them, so copying one song at a time "
                            f"can't work. In Music, turn on {COPY_SETTING}, then try again. The song this was found with "
                            "has been taken out again.", "copying")
                    if _has_own_copy(ws, t, got):
                        _delete_copies(ws, t, s)
    finally:
        m.save(ws.manifest)
    # Only now is it known which songs could be used.
    _add_playlists(build_plan(ws, m, music.library()), music, s, ui)
    clean_up(ws, m, music)  # anything Music was still busy with, or left by an interrupted run
    return s


def _add_playlists(plan: Plan, music: MusicApp, s: Session, ui: UI) -> None:
    lib = plan.library
    pids = plan.have | s.state()["added"]
    if plan.partial_playlists:  # ours, from an interrupted run
        music.remove(lib.persistent_id, s.journal, "playlist", plan.partial_playlists)
    for i, p in enumerate(plan.playlists, 1):
        ui.progress(i, len(plan.playlists), f"playlist {p.name}")
        parent = plan.playlist_pids.get(p.parent_id, "")
        tracks = [] if p.is_folder else [pids[x] for x in p.track_ids if x in pids]
        try:
            got = music.add_playlist(lib.persistent_id, s.journal, p.id, "folder" if p.is_folder else "playlist",
                                     _clean(p.name), parent, tracks)
            if got != len(tracks):
                ui.warn(f"Playlist {p.name}: {got} of {len(tracks)} songs were added.")
        except TuneLiftError as e:
            ui.warn(f"Playlist {p.name}: {e}")
        if pid := s.state()["playlist-added"].get(p.id):
            plan.playlist_pids[p.id] = pid


def _inside(ws: Workspace, location: str) -> bool:
    return bool(location) and Path(location).resolve().is_relative_to(ws.root.resolve())


def _check_first(t: Track, music: MusicApp, s: Session) -> ImportedState:
    """Check the first song came out right before committing to the rest."""
    undo = "Nothing else was imported. To remove the trial song, run: tunelift undo"
    pid = s.state()["added"].get(t.id)
    if not pid:
        raise TuneLiftError(f"Music did not accept the first song ({s.state()['failed'].get(t.id, 'no reason given')}). Nothing was imported.")
    got = music.inspect([pid]).get(pid)
    if not got or not got.present:
        raise TuneLiftError(f"The first song was added but cannot be found in the library. {undo}")
    if t.title and _norm(got.title) != _norm(_clean(t.title)):
        raise TuneLiftError(f"The first song came out as {got.title!r} instead of {t.title!r}. {undo}")
    if not got.location:
        raise TuneLiftError(f"Music did not report where it stored the first song. {undo}")
    return got


# Deleting the copies made on this Mac. Music has a preference for whether it copies the songs it is given, but it is
# undocumented and usually absent, so the only thing trusted is where Music says each song is, and what is there.

def _copies(ws: Workspace, t: Track) -> list[Path]:
    return [p for p in (ws.files / t.device_path, ws.prepared / t.device_path) if p.is_file()]


def _has_own_copy(ws: Workspace, t: Track, got: ImportedState | None) -> bool:
    """Whether Music holds a complete copy of this song outside the workspace."""
    if not got or not got.present or not got.location or _inside(ws, got.location):
        return False
    theirs, ours = Path(got.location), _copies(ws, t)
    try:
        if any(os.path.samefile(theirs, p) for p in ours):
            return False
        # Music rewrites tags, so the size may differ a little. When in doubt the copy here is kept.
        return (all(theirs.stat().st_size >= 0.9 * p.stat().st_size for p in ours)
                and audio.inspect(theirs)[0] == "ready"
                and all(abs(audio.seconds(theirs) - audio.seconds(p)) < 2 for p in ours))
    except OSError:
        return False


def _other_libraries(ws: Workspace, library: Path) -> set[str]:
    """Songs added to other libraries, which cannot be asked now and might play them from the workspace."""
    return {i for s in sessions(ws) if not same_path(Path(s.details["library_path"]), library) for i in s.state()["added"]}


def _delete_copies(ws: Workspace, t: Track, s: Session) -> None:
    if t.id not in _other_libraries(ws, Path(s.details["library_path"])):
        for p in _copies(ws, t):
            p.unlink()


@dataclass
class Copies:
    songs: list[Track] = field(default_factory=list)  # Music has its own copy, so the one here can go
    bytes: int = 0
    kept: int = 0
    kept_bytes: int = 0


def spare_copies(ws: Workspace, m: Manifest, music: MusicApp) -> Copies:
    """Find copies in the workspace that Music does not need."""
    library = music.preferences()[0]
    if library is None:
        raise TuneLiftError("Could not work out which library Music has open.")
    added: dict[str, str] = {}
    for s in sessions(ws):
        if same_path(Path(s.details["library_path"]), library):
            added |= s.state()["added"]
    here = [t for t in m.tracks if _copies(ws, t)]
    pids = [added[t.id] for t in here if t.id in added]
    found = music.inspect(pids) if pids else {}
    others, result = _other_libraries(ws, library), Copies()
    for t in here:
        size = sum(p.stat().st_size for p in _copies(ws, t))
        if t.id not in others and _has_own_copy(ws, t, found.get(added.get(t.id, ""))):
            result.songs.append(t)
            result.bytes += size
        else:
            result.kept += 1
            result.kept_bytes += size
    return result


def clean_up(ws: Workspace, m: Manifest, music: MusicApp) -> Copies:
    """Delete, not to the Trash, the copies Music does not need. The phone still has the originals."""
    result = spare_copies(ws, m, music)
    for t in result.songs:
        for p in _copies(ws, t):
            p.unlink()
    if not result.kept:
        shutil.rmtree(ws.artwork, ignore_errors=True)
    return result


@dataclass
class Report:
    added: int
    failed: list[tuple[str, str]]
    warnings: list[str]
    missing: int
    without_file: int
    playlists: int
    different: list[str]


def verify(m: Manifest, s: Session, music: MusicApp) -> Report:
    """Ask Music what it actually holds, rather than trusting the journal."""
    st = s.state()
    names = {t.id: t.label for t in m.tracks}
    by_id = {t.id: t for t in m.tracks}
    found = music.inspect(list(st["added"].values())) if st["added"] else {}
    different = []
    for i, pid in st["added"].items():
        t, x = by_id.get(i), found.get(pid)
        if not t or not x or not x.present:
            continue
        for what, want, got in (("title", t.title, x.title), ("artist", t.artist, x.artist), ("album", t.album, x.album),
                                ("rating", t.rating, x.rating), ("play count", t.play_count, x.play_count)):
            if want and (_clean(want) if isinstance(want, str) else want) != got:
                different.append(f"{t.label}: {what} is {got!r}, was {want!r} on the phone")
    return Report(
        different=different,
        added=sum(x.present for x in found.values()),
        failed=[(names.get(i, i), why) for i, why in st["failed"].items()],
        warnings=[f"{names.get(e[1], e[1])}: {e[2]}" for e in s.events() if e[0] == "warning"],
        missing=sum(not x.present for x in found.values()),
        without_file=sum(x.present and not x.location for x in found.values()),
        playlists=len(st["playlist-done"]),
    )


def undo(s: Session, music: MusicApp, ui: UI) -> tuple[int, int, list[str]]:
    """Remove only what this session added. Returns (tracks, playlists, files that could not be moved to the Trash)."""
    lib = music.library()
    if not same_path(Path(s.details["library_path"]), lib.path):
        raise TuneLiftError(f"That import went into a different library ({s.details['library_path']}). Open that one in Music first.")
    music.expected = lib.path
    st = s.state()
    tracks, playlists = list(st["added"].values()), list(st["playlist-added"].values())
    if not tracks and not playlists:
        raise TuneLiftError("There is nothing left to undo in that import.")
    ui.info(f"Removing {len(tracks)} songs and {len(playlists)} playlists and folders that TuneLift added on "
            f"{s.details['started'][:16].replace('T', ' ')} to {lib.path}.")
    p = music.remove(lib.persistent_id, s.journal, "playlist", playlists[::-1]) if playlists else 0
    # Music asks about each song's file as it is deleted, unless the file has already gone. Only copies that
    # Music made in its own media folder are moved, never the ones pulled from the phone.
    media = lib.media_folder.resolve() if lib.media_folder else None
    files = [x.location for x in music.inspect(tracks).values()
             if x.location and media and Path(x.location).resolve().is_relative_to(media)] if tracks else []
    left = music.trash(files) if files else []
    t = music.remove(lib.persistent_id, s.journal, "track", tracks) if tracks else 0
    return t, p, left
