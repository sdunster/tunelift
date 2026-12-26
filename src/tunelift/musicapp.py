"""Everything that talks to the Music app. Writes go through its scripting interface only;
its database files are copied for backup but never edited."""

from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from urllib.parse import unquote, urlparse

from .models import TuneLiftError

US, RS = "\x1f", "\x1e"
# Outside a tell block AppleScript may render these as raw codes, such as «constant ****kUpl».
SYNCED = ("uploaded", "matched", "subscription", "kUpl", "kMat", "kSub")


@dataclass
class ExistingTrack:
    pid: str
    title: str
    artist: str
    album: str
    seconds: float


@dataclass
class LibraryInfo:
    path: Path | None
    media_folder: Path | None
    persistent_id: str
    music_version: str
    track_count: int
    playlist_count: int
    playing: bool
    cloud_synced: int
    playlist_names: list[str] = field(default_factory=list)
    playlist_sizes: dict[str, int] = field(default_factory=dict)  # by persistent ID, folders included
    tracks: list[ExistingTrack] = field(default_factory=list)


@dataclass
class ImportedState:
    present: bool
    title: str = ""
    artist: str = ""
    album: str = ""
    rating: int = 0
    play_count: int = 0
    location: str = ""


def _number(text: str) -> float:
    try:
        return float(text.replace(",", "."))
    except ValueError:
        return 0.0


def same_path(a: Path | None, b: Path | None) -> bool:
    return a is not None and b is not None and os.path.realpath(a) == os.path.realpath(b)


class MusicApp:
    # The library every write must go to. Music's scripting has no ID that differs between libraries
    # (the "library playlist" ID is the same in all of them), so the path is what tells them apart.
    expected: Path | None = None

    def _check_library(self) -> None:
        if not same_path(self.preferences()[0], self.expected):
            raise TuneLiftError("Music has switched to a different library. Stopped without touching it.")

    def _run(self, script: str, *args: str, timeout: int = 900) -> str:
        source = (resources.files("tunelift") / "scripts" / f"{script}.applescript").read_text(encoding="utf-8")
        try:
            r = subprocess.run(["/usr/bin/osascript", "-", *args], input=source, capture_output=True,
                               text=True, encoding="utf-8", timeout=timeout)
        except subprocess.TimeoutExpired as e:
            raise TuneLiftError(
                "Music did not answer. Look for a permission prompt or an open dialog in Music, deal with it, and try again.", "automation"
            ) from e
        if r.returncode == 0:
            return r.stdout.removesuffix("\n")
        error = r.stderr.strip()
        if "-1743" in error:
            raise TuneLiftError("macOS is blocking control of Music. Allow it in System Settings > Privacy & Security > Automation, then try again.", "automation")
        if "TUNELIFT-WRONG-LIBRARY" in error:
            raise TuneLiftError("Music has switched to a different library. Stopped without touching it.")
        raise TuneLiftError(f"Music reported a problem: {error}")

    # Reading

    def preferences(self) -> tuple[Path | None, Path | None]:
        """(library, media folder) that Music last opened."""
        r = subprocess.run(["/usr/bin/defaults", "export", "com.apple.Music", "-"], capture_output=True)
        try:
            prefs = plistlib.loads(r.stdout)
        except Exception:
            return None, None

        def path(key: str) -> Path | None:
            url = prefs.get(key)
            return Path(unquote(urlparse(url).path)) if isinstance(url, str) and url.startswith("file:") else None

        return path("library-url"), path("media-folder-url")

    def is_running(self) -> bool:
        return subprocess.run(["/usr/bin/pgrep", "-x", "Music"], capture_output=True).returncode == 0

    def library(self, timeout: int = 180) -> LibraryInfo:
        parts = self._run("snapshot", timeout=timeout).split(RS)
        version, pid, count, playlists, state = parts[0].split(US)
        library, media = self.preferences()
        info = LibraryInfo(library, media, pid, version, int(count), int(playlists), state == "playing", 0,
                           parts[1].split(US) if parts[1] else [])
        sizes = parts[2].split(US) if parts[2] else []
        info.playlist_sizes = {i: int(n) for i, n in zip(sizes[::2], sizes[1::2], strict=True)}
        if len(parts) > 3:
            columns = [p.split(US) for p in parts[3:]]
            if len({len(c) for c in columns}) != 1 or len(columns[0]) != info.track_count:
                raise TuneLiftError("The Music library changed while it was being read. Let it settle and try again.")
            for i, title, artist, album, length, cloud in zip(*columns):
                info.tracks.append(ExistingTrack(i, title, artist, album, _number(length)))
                info.cloud_synced += any(s in cloud for s in SYNCED)
        return info

    def inspect(self, pids: list[str]) -> dict[str, ImportedState]:
        result = {}
        for start in range(0, len(pids), 100):
            for line in self._run("inspect", *pids[start:start + 100]).split(RS):
                f = line.split(US)
                result[f[0]] = (
                    ImportedState(True, f[2], f[3], f[4], int(_number(f[5])), int(_number(f[6])), f[7])
                    if f[1] == "present" else ImportedState(False)
                )
        return result

    # Writing

    def add(self, library_id: str, batch: Path, journal: Path) -> None:
        self._check_library()
        self._run("add", library_id, str(batch), str(journal), timeout=1800)

    def add_playlist(self, library_id: str, journal: Path, source_id: str, kind: str, name: str,
                     parent: str, track_pids: list[str]) -> int:
        self._check_library()
        return int(self._run("playlist", library_id, str(journal), source_id, kind, name, parent, *track_pids, timeout=1800))

    def remove(self, library_id: str, journal: Path, kind: str, pids: list[str]) -> int:
        self._check_library()
        return sum(int(self._run("remove", library_id, str(journal), kind, *pids[s:s + 100], timeout=1800))
                   for s in range(0, len(pids), 100))

    def trash(self, files: list[str]) -> list[str]:
        """Move files to the Trash. Returns any that could not be moved."""
        script = (resources.files("tunelift") / "scripts" / "trash.js").read_text(encoding="utf-8")
        failed: list[str] = []
        for start in range(0, len(files), 100):
            r = subprocess.run(["/usr/bin/osascript", "-l", "JavaScript", "-", *files[start:start + 100]],
                               input=script, capture_output=True, text=True, encoding="utf-8", timeout=120)
            failed += files[start:start + 100] if r.returncode else [f for f in r.stdout.removesuffix("\n").split(RS) if f]
        return failed

    # Backup

    def quit(self) -> None:
        if not self.is_running():
            return
        self._run("quit", timeout=60)
        for _ in range(60):
            if not self.is_running():
                time.sleep(2)  # its helper flushes the library just after the app exits
                return
            time.sleep(0.5)
        raise TuneLiftError("Music did not quit. Close any open dialogs in Music and try again.")

    def launch(self) -> None:
        subprocess.run(["/usr/bin/open", "-g", "-a", "Music"], check=True)

    def backup(self, library: Path, destination: Path) -> Path:
        """Copy the library database (not the songs). Music must be closed."""
        if self.is_running():
            raise TuneLiftError("Music reopened during the backup. Close it and try again.")
        target = destination / library.name
        if target.exists():
            raise TuneLiftError(f"A backup already exists at {target}.")
        destination.mkdir(parents=True, exist_ok=True)

        def sizes(root: Path) -> dict[str, int]:
            return {os.path.relpath(os.path.join(d, f), root): os.lstat(os.path.join(d, f)).st_size
                    for d, _, files in os.walk(root) for f in files}

        before = sizes(library)
        shutil.copytree(library, target, symlinks=True)
        if not before or sizes(target) != before or sizes(library) != before:
            raise TuneLiftError("The library backup did not verify, so nothing was imported.")
        return target
