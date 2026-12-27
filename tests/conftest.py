import shutil
import sqlite3
import subprocess
import time
from pathlib import Path

import pytest

from tunelift.importer import US
from tunelift.models import TuneLiftError
from tunelift.musicapp import RS, ExistingTrack, ImportedState, LibraryInfo

SCHEMA = """
CREATE TABLE item (item_pid INTEGER PRIMARY KEY, media_type INTEGER, item_artist_pid INTEGER DEFAULT 0, album_pid INTEGER DEFAULT 0,
  album_artist_pid INTEGER DEFAULT 0, composer_pid INTEGER DEFAULT 0, genre_id INTEGER DEFAULT 0, disc_number INTEGER DEFAULT 0,
  track_number INTEGER DEFAULT 0, base_location_id INTEGER DEFAULT 0, is_compilation INTEGER DEFAULT 0, date_added INTEGER DEFAULT 0);
CREATE TABLE item_extra (item_pid INTEGER PRIMARY KEY, title TEXT, sort_title TEXT, disc_count INTEGER DEFAULT 0, track_count INTEGER DEFAULT 0,
  total_time_ms REAL DEFAULT 0, year INTEGER DEFAULT 0, location TEXT DEFAULT '', file_size INTEGER DEFAULT 0, comment TEXT, grouping TEXT,
  bpm INTEGER DEFAULT 0, is_user_disabled INTEGER DEFAULT 0);
CREATE TABLE item_stats (item_pid INTEGER PRIMARY KEY, user_rating INTEGER DEFAULT 0, user_rating_is_derived INTEGER DEFAULT 0,
  play_count_user INTEGER DEFAULT 0, skip_count_user INTEGER DEFAULT 0, date_played INTEGER DEFAULT 0, date_skipped INTEGER DEFAULT 0,
  liked_state INTEGER DEFAULT 0);
CREATE TABLE lyrics (item_pid INTEGER PRIMARY KEY, lyrics TEXT DEFAULT '');
CREATE TABLE base_location (base_location_id INTEGER PRIMARY KEY, path TEXT);
CREATE TABLE item_artist (item_artist_pid INTEGER PRIMARY KEY, item_artist TEXT, sort_item_artist TEXT);
CREATE TABLE album (album_pid INTEGER PRIMARY KEY, album TEXT, sort_album TEXT);
CREATE TABLE container (container_pid INTEGER PRIMARY KEY, distinguished_kind INTEGER DEFAULT 0, name TEXT, parent_pid INTEGER DEFAULT 0,
  is_hidden INTEGER DEFAULT 0, smart_is_folder INTEGER DEFAULT 0, smart_is_dynamic INTEGER DEFAULT 0, smart_is_genius INTEGER DEFAULT 0);
CREATE TABLE container_item (container_item_pid INTEGER PRIMARY KEY, container_pid INTEGER, item_pid INTEGER, position INTEGER);
CREATE TABLE artwork (artwork_token TEXT, relative_path TEXT);
CREATE TABLE artwork_token (artwork_token TEXT, entity_pid INTEGER, entity_type INTEGER);
INSERT INTO base_location VALUES (1,'iTunes_Control/Music/F00'),(2,'iTunes_Control/Music/F01');
INSERT INTO item_artist VALUES (10,'Björk','Bjork'),(11,'The Beatles','Beatles');
INSERT INTO album VALUES (20,'Homogenic',NULL),(21,'Help!','Help!');
"""
BIG = 9007199254740993  # not representable as a double


@pytest.fixture(scope="session")
def sounds(tmp_path_factory):
    d = tmp_path_factory.mktemp("sounds")
    base = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=3"]
    jobs = [subprocess.Popen(base + ["-c:a", "aac", str(d / "a.m4a")]),
            subprocess.Popen(base + ["-metadata", "title=Tagged", "-metadata", "artist=Tagger", str(d / "b.mp3")]),
            subprocess.Popen(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=red:s=32x32", "-frames:v", "1", str(d / "c.jpg")])]
    assert all(j.wait() == 0 for j in jobs)
    data = (d / "a.m4a").read_bytes()
    assert data.count(b"mp4a") == 1
    (d / "drm.m4a").write_bytes(data.replace(b"mp4a", b"drms"))
    return d


@pytest.fixture
def phone(tmp_path, sounds):
    root = tmp_path / "phone"
    for d in ("iTunes_Control/iTunes/Artwork/Originals/ab", "iTunes_Control/Music/F00", "iTunes_Control/Music/F01"):
        (root / d).mkdir(parents=True)
    f0, f1 = root / "iTunes_Control/Music/F00", root / "iTunes_Control/Music/F01"
    shutil.copy(sounds / "a.m4a", f0 / "AAAA.m4a")
    shutil.copy(sounds / "b.mp3", f1 / "BBBB.mp3")
    shutil.copy(sounds / "drm.m4a", f0 / "CCCC.m4a")
    (f0 / "DDDD.m4p").write_bytes(b"protected")
    shutil.copy(sounds / "b.mp3", f1 / "ZZZZ.mp3")  # not in the database
    shutil.copy(sounds / "c.jpg", root / "iTunes_Control/iTunes/Artwork/Originals/ab/cover")
    live = root / "live.db"
    db = sqlite3.connect(live)
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript(SCHEMA)
    db.executemany("INSERT INTO item (item_pid,media_type,item_artist_pid,album_pid,track_number,base_location_id,date_added) VALUES (?,?,?,?,?,?,?)", [
        (BIG, 8, 10, 20, 2, 1, 700000200), (-5, 8, 11, 21, 1, 2, 700000100), (3, 8, 10, 20, 3, 1, 1), (4, 8, 10, 20, 4, 1, 1),
        (5, 8, 10, 20, 5, 0, 1), (6, 8, 10, 20, 6, 1, 1), (7, 4, 0, 0, 0, 1, 1), (8, 8, 10, 20, 7, 1, 1)])
    db.executemany("INSERT INTO item_extra (item_pid,title,sort_title,location,total_time_ms,year) VALUES (?,?,?,?,?,?)", [
        (BIG, "Jóga", "Joga", "AAAA.m4a", 3000, 1997), (-5, "Help!", None, "BBBB.mp3", 3000, 1965), (3, "Locked", None, "CCCC.m4a", 3000, 0),
        (4, "Older", None, "DDDD.m4p", 3000, 0), (5, "Cloud", None, "", 3000, 0), (6, "Gone", None, "EEEE.m4a", 3000, 0),
        (7, "Podcast", None, "P.mp3", 3000, 0), (8, "Evil", None, "../../../../etc/passwd", 3000, 0)])
    db.execute("INSERT INTO item_stats VALUES (?,80,0,42,3,700000300,0,2)", (BIG,))
    db.execute("INSERT INTO item_stats VALUES (-5,60,1,0,0,0,0,0)")
    db.execute("INSERT INTO lyrics VALUES (?, 'line one\nline two')", (BIG,))
    db.executemany("INSERT INTO container (container_pid,distinguished_kind,name,parent_pid,smart_is_folder,smart_is_dynamic) VALUES (?,?,?,?,?,?)", [
        (100, 0, "Mix", 102, 0, 0), (101, 5, "Library", 0, 0, 0), (102, 0, "Folder", 0, 1, 0), (103, 0, "Smart", 0, 0, 1), (104, 0, "All locked", 0, 0, 0)])
    db.executemany("INSERT INTO container_item (container_pid,item_pid,position) VALUES (?,?,?)", [
        (100, -5, 2), (100, BIG, 1), (100, -5, 3), (100, 3, 4), (103, BIG, 0), (104, 3, 0)])
    db.execute("INSERT INTO artwork VALUES ('t','ab/cover')")
    db.execute("INSERT INTO artwork_token VALUES ('t',20,4)")
    db.commit()
    db.execute("PRAGMA writable_schema=ON")  # as on iOS 27: a virtual table whose module only Apple has
    db.execute("INSERT INTO sqlite_master VALUES ('table','item_to_container','item_to_container',0,'CREATE VIRTUAL TABLE item_to_container USING ML3ContainerItemToContainer (item_pid INTEGER)')")
    db.commit()
    target = root / "iTunes_Control/iTunes/MediaLibrary.sqlitedb"
    shutil.copy(live, target)
    shutil.copy(str(live) + "-wal", str(target) + "-wal")
    db.close()
    live.unlink()
    return root


class FakeUI:
    def __init__(self):
        self.warnings, self.messages, self.steps = [], [], []

    def info(self, m): self.messages.append(m)
    def warn(self, m): self.warnings.append(m)
    def progress(self, *a): self.steps.append(a)


class FakeMusic:
    """Behaves like MusicApp, reading the same batch format and writing the same journal."""

    def __init__(self, root: Path, copies=True):
        self.lib_path = root / "Test.musiclibrary"
        self.lib_path.mkdir()
        (self.lib_path / "Library.musicdb").write_bytes(b"db")
        self.media = root / "Media"
        self.media.mkdir()
        self.id, self.copies, self.n = "LIB1", copies, 0
        self.tracks, self.lists, self.writes = {}, {}, []
        self.running, self.crash_after, self.delay = True, None, 0

    def existing(self, title, artist, album, seconds=3.0):
        self.n += 1
        self.tracks[f"X{self.n}"] = {"name": title, "artist": artist, "album": album, "s": seconds, "loc": "/x"}
        return f"X{self.n}"

    def library(self, timeout=0):
        return LibraryInfo(self.lib_path, self.media, self.id, "1", len(self.tracks), len(self.lists), False, 0,
                           [v[1] for v in self.lists.values() if v[0] != "folder"],
                           {p: sum(t in self.tracks for t in v[3]) for p, v in self.lists.items()},
                           [ExistingTrack(p, t.get("name", ""), t.get("artist", ""), t.get("album", ""), t["s"]) for p, t in self.tracks.items()])

    def preferences(self): return self.lib_path, self.media

    def quit(self): self.running = False
    def launch(self): self.running = True

    def backup(self, library, destination):
        assert not self.running
        shutil.copytree(library, destination / library.name)
        return destination / library.name

    def _log(self, journal, *parts):
        with journal.open("a", encoding="utf-8") as f:
            f.write(US.join(parts) + "\n")

    def add(self, library_id, batch, journal):
        assert library_id == self.id and self.running
        for rec in batch.read_text(encoding="utf-8").split(RS):
            item, action, target, *rest = rec.split(US)
            self.writes.append((action, item))
            if action == "add":
                self.n += 1
                pid = f"N{self.n}"
                loc = self.media / f"{self.n}{Path(target).suffix}" if self.copies else Path(target)
                if self.copies:
                    shutil.copy(target, loc)
                self.tracks[pid] = {"s": 3.0, "loc": str(loc)}
                self._log(journal, "added", item, pid)
                if self.crash_after is not None and len(self.writes) >= self.crash_after:
                    self.crash_after = None
                    raise TuneLiftError("crash")
            else:
                pid = target
            self.tracks[pid] |= dict(zip(rest[::2], rest[1::2], strict=True))
            self._log(journal, "done", item, pid)
            time.sleep(self.delay)

    def inspect(self, pids):
        return {p: ImportedState(True, t.get("name", ""), t.get("artist", ""), t.get("album", ""), int(t.get("rating", 0)),
                                 int(t.get("played count", 0)), t["loc"]) if (t := self.tracks.get(p)) else ImportedState(False) for p in pids}

    def add_playlist(self, library_id, journal, source_id, kind, name, parent, track_pids):
        assert library_id == self.id and all(p in self.tracks for p in track_pids) and (not parent or parent in self.lists)
        self.n += 1
        self.lists[f"P{self.n}"] = (kind, name, parent, track_pids)
        self._log(journal, "playlist-added", source_id, f"P{self.n}")
        self._log(journal, "playlist-done", source_id, f"P{self.n}")
        return len(track_pids)

    def trash(self, files):
        for f in files:
            assert Path(f).is_relative_to(self.media)
            Path(f).unlink()
        return []

    def remove(self, library_id, journal, kind, pids):
        store = self.tracks if kind == "track" else self.lists
        n = 0
        for p in pids:
            n += store.pop(p, None) is not None
            self._log(journal, "removed", kind, p)
        return n
