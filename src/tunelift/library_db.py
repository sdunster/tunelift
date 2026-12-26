"""Read tracks and playlists from a copy of the phone's MediaLibrary.sqlitedb.

Apple does not document this schema and changes it between iOS versions, so optional columns
are looked up rather than assumed. Only a handful are required.
"""

from __future__ import annotations

import posixpath
import sqlite3
from pathlib import Path

from .models import Playlist, Track, TuneLiftError

APPLE_EPOCH = 978307200  # 2001-01-01 in Unix time
MEDIA_TYPE_MUSIC = 8
LIKED = 2
ARTWORK_ROOT = "iTunes_Control/iTunes/Artwork/Originals"
ENTITY_ITEM, ENTITY_ALBUM = 0, 4

REQUIRED = {
    "item": {"item_pid", "base_location_id"},
    "item_extra": {"item_pid", "title", "location"},
    "base_location": {"base_location_id", "path"},
}

USED = {*REQUIRED, "item_playback", "item_stats", "item_artist", "album", "album_artist", "composer", "genre",
        "lyrics", "container", "container_item", "artwork", "artwork_token"}


class UnsupportedSchema(TuneLiftError):
    pass


def _unix(value) -> float | None:
    return float(value) + APPLE_EPOCH if value and value > 0 else None


def safe_device_path(*parts: str) -> str | None:
    """Join a path from the database, refusing one that leaves the media folder."""
    path = posixpath.normpath(posixpath.join(*[p for p in parts if p])).lstrip("/")
    if not path or path == "." or path.split("/")[0] == ".." or "\0" in path:
        return None
    return path


class LibraryDatabase:
    def __init__(self, path: Path):
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.text_factory = lambda b: b.decode("utf-8", "replace")
        try:
            # iOS adds virtual tables backed by code only Apple has. Touching one, even through a
            # whole-database check, is an error, so look at ordinary tables one at a time.
            tables = [r[0] for r in self.db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND sql NOT LIKE 'CREATE VIRTUAL%'")]
            self.columns = {
                t: {r["name"] for r in self.db.execute('PRAGMA table_info("%s")' % t.replace('"', '""'))}
                for t in tables
            }
            for table in USED & set(tables):
                check = self.db.execute(f"PRAGMA quick_check({table})").fetchone()[0]
                if check != "ok":
                    self.db.close()
                    raise UnsupportedSchema(f"The copied music database is damaged: {check}")
        except sqlite3.DatabaseError as e:
            self.db.close()
            raise UnsupportedSchema(f"The phone's music database could not be read: {e}") from e
        for table, needed in REQUIRED.items():
            missing = needed - self.columns.get(table, set())
            if missing:
                self.db.close()
                raise UnsupportedSchema(
                    f"This iOS version stores its library differently ({table} lacks {', '.join(sorted(missing))})."
                )

    def close(self) -> None:
        self.db.close()

    def has(self, table: str, column: str) -> bool:
        return column in self.columns.get(table, ())

    def missing_optional(self) -> list[str]:
        """Metadata this database cannot give us, so that losing it is never silent."""
        wanted = {
            "ratings": ("item_stats", "user_rating"),
            "play counts": ("item_stats", "play_count_user"),
            "favourites": ("item_stats", "liked_state"),
            "lyrics": ("lyrics", "lyrics"),
            "playlists": ("container_item", "container_pid"),
            "artwork": ("artwork", "relative_path"),
        }
        return [name for name, (t, c) in wanted.items() if not self.has(t, c)]

    def tracks(self) -> tuple[list[Track], int, int]:
        """Return (tracks with a file on the phone, cloud-only count, non-music count)."""
        fields = {
            "title": ("item_extra", "title"), "sort_title": ("item_extra", "sort_title"),
            "location": ("item_extra", "location"), "base": ("base_location", "path"),
            "media_type": ("item", "media_type"), "album_pid": ("item", "album_pid"),
            "track_number": ("item", "track_number"), "disc_number": ("item", "disc_number"),
            "compilation": ("item", "is_compilation"), "added": ("item", "date_added"),
            "artist": ("item_artist", "item_artist"), "sort_artist": ("item_artist", "sort_item_artist"),
            "album": ("album", "album"), "sort_album": ("album", "sort_album"),
            "album_artist": ("album_artist", "album_artist"),
            "sort_album_artist": ("album_artist", "sort_album_artist"),
            "composer": ("composer", "composer"), "sort_composer": ("composer", "sort_composer"),
            "genre": ("genre", "genre"),
            "track_count": ("item_extra", "track_count"), "disc_count": ("item_extra", "disc_count"),
            "duration_ms": ("item_extra", "total_time_ms"), "year": ("item_extra", "year"),
            "comment": ("item_extra", "comment"), "grouping": ("item_extra", "grouping"),
            "bpm": ("item_extra", "bpm"), "disabled": ("item_extra", "is_user_disabled"),
            "work": ("item_extra", "classical_work"), "movement": ("item_extra", "classical_movement"),
            "movement_number": ("item_extra", "classical_movement_number"),
            "movement_count": ("item_extra", "classical_movement_count"),
            "size": ("item_extra", "file_size"),
            "start_ms": ("item_playback", "start_time_ms"), "stop_ms": ("item_playback", "stop_time_ms"),
            "rating": ("item_stats", "user_rating"), "derived": ("item_stats", "user_rating_is_derived"),
            "liked": ("item_stats", "liked_state"),
            "plays": ("item_stats", "play_count_user"), "skips": ("item_stats", "skip_count_user"),
            "played": ("item_stats", "date_played"), "skipped": ("item_stats", "date_skipped"),
            "lyrics": ("lyrics", "lyrics"),
        }
        select = [
            f'"{t}"."{c}" AS "{alias}"' if self.has(t, c) else f'NULL AS "{alias}"'
            for alias, (t, c) in fields.items()
        ]
        joins = [
            f'LEFT JOIN "{t}" ON "{t}"."{key}" = item."{key}"'
            for t, key in [
                ("item_extra", "item_pid"), ("base_location", "base_location_id"),
                ("item_playback", "item_pid"), ("item_stats", "item_pid"), ("lyrics", "item_pid"),
                ("item_artist", "item_artist_pid"), ("album", "album_pid"),
                ("album_artist", "album_artist_pid"), ("composer", "composer_pid"), ("genre", "genre_id"),
            ]
            if self.has(t, key) and self.has("item", key)
        ]
        # A table that cannot be joined must not be selected from either.
        joined = {"item"} | {j.split('"')[1] for j in joins}
        select = [s if s.startswith("NULL") or s.split('"')[1] in joined else "NULL AS " + s.split(" AS ")[1] for s in select]
        rows = self.db.execute(f"SELECT item.item_pid AS pid, {', '.join(select)} FROM item {' '.join(joins)}")

        tracks, cloud_only, not_music = [], 0, 0
        for r in rows:
            if r["media_type"] is not None and not r["media_type"] & MEDIA_TYPE_MUSIC:
                not_music += 1
                continue
            path = safe_device_path(r["base"] or "", r["location"]) if r["location"] else None
            if path is None:
                cloud_only += 1
                continue
            text = {k: r[k] or "" for k in (
                "title", "sort_title", "artist", "sort_artist", "album", "sort_album", "album_artist",
                "sort_album_artist", "composer", "sort_composer", "genre", "comment", "grouping",
                "work", "movement", "lyrics")}
            number = {k: max(0, int(r[k] or 0)) for k in (
                "year", "track_number", "track_count", "disc_number", "disc_count", "bpm",
                "duration_ms", "start_ms", "stop_ms", "movement_number", "movement_count", "size")}
            rating = int(r["rating"] or 0)
            tracks.append(Track(
                id=str(r["pid"]), device_path=path, **text, **number,
                compilation=bool(r["compilation"]), disabled=bool(r["disabled"]),
                rating=rating if 0 < rating <= 100 and not r["derived"] else 0,
                favorited=r["liked"] == LIKED,
                play_count=max(0, r["plays"] or 0), skip_count=max(0, r["skips"] or 0),
                played_at=_unix(r["played"]), skipped_at=_unix(r["skipped"]), added_at=_unix(r["added"]),
                artwork_device_path=self._artwork(r["pid"], r["album_pid"]),
            ))
        return tracks, cloud_only, not_music

    def _artwork(self, item_pid: int, album_pid: int | None) -> str:
        if not (self.has("artwork", "relative_path") and self.has("artwork_token", "entity_pid")):
            return ""
        for pid, kind in ((item_pid, ENTITY_ITEM), (album_pid, ENTITY_ALBUM)):
            row = pid and self.db.execute(
                "SELECT a.relative_path FROM artwork_token t JOIN artwork a ON a.artwork_token = t.artwork_token "
                "WHERE t.entity_pid = ? AND t.entity_type = ? AND a.relative_path != '' LIMIT 1", (pid, kind),
            ).fetchone()
            if row:
                return safe_device_path(ARTWORK_ROOT, row[0]) or ""
        return ""

    def playlists(self) -> list[Playlist]:
        if not (self.has("container", "name") and self.has("container_item", "container_pid")):
            return []

        def col(name: str) -> str:
            return name if self.has("container", name) else f"0 AS {name}"

        rows = self.db.execute(
            f"SELECT container_pid, name, {col('distinguished_kind')}, {col('parent_pid')}, {col('is_hidden')}, "
            f"{col('smart_is_folder')}, {col('smart_is_dynamic')}, {col('smart_is_genius')} FROM container"
        ).fetchall()
        kept = {
            r["container_pid"]: r for r in rows
            if not r["distinguished_kind"] and not r["is_hidden"] and (r["name"] or "").strip()
        }
        order = "position" if self.has("container_item", "position") else "rowid"
        result = []
        for pid, r in kept.items():
            folder = bool(r["smart_is_folder"])
            ids = [] if folder else [
                str(i[0]) for i in self.db.execute(
                    f"SELECT item_pid FROM container_item WHERE container_pid = ? ORDER BY {order}", (pid,))
            ]
            result.append(Playlist(
                id=str(pid), name=r["name"].strip(), is_folder=folder,
                parent_id=str(r["parent_pid"]) if r["parent_pid"] in kept else "",
                is_smart=bool(r["smart_is_dynamic"] or r["smart_is_genius"]), track_ids=ids,
            ))
        return result
