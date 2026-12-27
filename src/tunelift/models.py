"""Plain data shared by every stage. No I/O except the manifest file."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

MANIFEST_VERSION = 1


class TuneLiftError(Exception):
    """A problem worth showing to the user as-is, without a traceback.

    `code` lets the app offer a fitting button: "automation", "device", "library", "space" (may not fit),
    "space-songs" (will not fit) or "copying" (Music is not copying the songs it is given).
    """

    def __init__(self, message: str, code: str = ""):
        super().__init__(message)
        self.code = code


@dataclass
class Track:
    id: str  # the phone's item_pid, as text: it does not fit in a JSON double
    device_path: str  # relative to the phone's media folder
    title: str = ""
    artist: str = ""
    album: str = ""
    album_artist: str = ""
    composer: str = ""
    genre: str = ""
    sort_title: str = ""
    sort_artist: str = ""
    sort_album: str = ""
    sort_album_artist: str = ""
    sort_composer: str = ""
    comment: str = ""
    grouping: str = ""
    lyrics: str = ""
    work: str = ""
    movement: str = ""
    movement_number: int = 0
    movement_count: int = 0
    year: int = 0
    track_number: int = 0
    track_count: int = 0
    disc_number: int = 0
    disc_count: int = 0
    bpm: int = 0
    compilation: bool = False
    disabled: bool = False
    duration_ms: int = 0
    start_ms: int = 0
    stop_ms: int = 0
    rating: int = 0  # 0-100, 20 per star
    favorited: bool = False
    play_count: int = 0
    skip_count: int = 0
    played_at: float | None = None  # Unix seconds
    skipped_at: float | None = None
    added_at: float | None = None
    artwork_device_path: str = ""
    size: int = 0
    # Filled in by the pull:
    status: str = "pending"  # pending | ready | drm | missing | failed | unsupported
    detail: str = ""
    local_path: str = ""  # relative to the workspace
    from_database: bool = True

    @property
    def label(self) -> str:
        return f"{self.artist or 'Unknown Artist'} - {self.title or Path(self.device_path).name}"


@dataclass
class Playlist:
    id: str
    name: str
    parent_id: str = ""
    is_folder: bool = False
    is_smart: bool = False
    track_ids: list[str] = field(default_factory=list)


@dataclass
class Manifest:
    device_name: str
    udid: str
    ios_version: str
    tracks: list[Track] = field(default_factory=list)
    playlists: list[Playlist] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    cloud_only: int = 0
    not_music: int = 0
    unlisted: list[str] = field(default_factory=list)
    version: int = MANIFEST_VERSION

    def save(self, path: Path) -> None:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(self), ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, path)

    @classmethod
    def load(cls, path: Path) -> "Manifest":
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise TuneLiftError(f"Nothing has been copied from a phone yet: {path} does not exist.") from None
        except ValueError as e:
            raise TuneLiftError(f"{path} is damaged ({e}). Run the pull again.") from e
        if raw.get("version") != MANIFEST_VERSION:
            raise TuneLiftError(f"{path} was written by a different version of TuneLift. Run the pull again.")
        raw["tracks"] = [Track(**t) for t in raw["tracks"]]
        raw["playlists"] = [Playlist(**p) for p in raw["playlists"]]
        return cls(**raw)
