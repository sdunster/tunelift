import asyncio
import subprocess
from importlib import resources

import pytest
from conftest import BIG, FakeMusic, FakeUI

from tunelift import importer
from tunelift.device import FolderSource
from tunelift.models import TuneLiftError
from tunelift.musicapp import MusicApp
from tunelift.pull import Workspace, pull


@pytest.fixture
def ready(phone, tmp_path):
    ws = Workspace(tmp_path / "ws")
    m = asyncio.run(pull(FolderSource(phone, "Test"), ws, FakeUI()))
    return ws, m, FakeMusic(tmp_path)


def go(ready, ui=None):
    ws, m, music = ready
    return importer.run_import(ws, m, importer.build_plan(ws, m, music.library()), music, ui or FakeUI())


def test_full_import(ready):
    ws, m, music = ready
    keep = music.existing("Other", "Someone", "Thing")
    s = go(ready)
    new = {t["name"]: t for p, t in music.tracks.items() if p != keep}
    assert set(new) == {"Jóga", "Help!"}
    j = new["Jóga"]
    assert (j["rating"], j["played count"], j["favorited"], j["sort artist"]) == ("80", "42", "True", "Bjork")
    assert j["lyrics"] == "line one\nline two" and "played date" in j and "skipped date" not in j
    assert [i for a, i in music.writes] == ["-5", str(BIG)]  # oldest first
    pid = {t["name"]: p for p, t in music.tracks.items()}
    lists = {n: (k, par, t) for k, n, par, t in music.lists.values()}
    folder = next(p for p, v in music.lists.items() if v[1] == "Folder")
    assert lists["Mix"] == ("playlist", folder, [pid["Jóga"], pid["Help!"], pid["Help!"]])
    assert "All locked" not in lists
    r = importer.verify(m, s, music)
    assert (r.added, r.failed, r.missing, r.without_file, r.playlists) == (2, [], 0, 0, 3)
    assert (s.folder / "backup/Test.musiclibrary/Library.musicdb").exists()


def test_existing_playlist_names_are_not_duplicated(ready):
    ws, m, music = ready
    music.lists["MINE"] = ("playlist", "mix", "", [])
    plan = importer.build_plan(ws, m, music.library())
    assert plan.same_name == ["Mix"] and [p.name for p in plan.playlists] == ["Smart"]
    go(ready)
    assert music.lists["MINE"] == ("playlist", "mix", "", []) and len(music.lists) == 2
    assert not importer.build_plan(ws, m, music.library()).playlists


def test_progress_counts_every_song(ready):
    ws, m, music = ready
    music.delay, ui = 0.7, FakeUI()
    go(ready, ui)
    assert [x[:2] for x in ui.steps if not x[2].startswith("playlist")] == [(1, 2), (2, 2)]


def test_songs_deleted_in_music_then_imported_again(ready):
    ws, m, music = ready
    go(ready)
    smart = next(p for p, v in music.lists.items() if v[1] == "Smart")
    del music.lists[smart]  # deleted by hand
    music.tracks.clear()  # leaves "Mix" empty
    go(ready)
    pid = {t["name"]: p for p, t in music.tracks.items()}
    lists = [(v[1], v[3]) for v in music.lists.values()]
    assert sorted(lists) == [("Folder", []), ("Mix", [pid["Jóga"], pid["Help!"], pid["Help!"]]), ("Smart", [pid["Jóga"]])]
    assert not importer.build_plan(ws, m, music.library()).has_work


def test_verify_reports_lost_details(ready):
    _, m, music = ready
    s = go(ready)
    pid = next(p for p, t in music.tracks.items() if t["name"] == "Jóga")
    music.tracks[pid] |= {"artist": "", "rating": "0"}
    assert len(importer.verify(m, s, music).different) == 2


def test_running_again_adds_nothing(ready):
    ws, m, music = ready
    go(ready)
    plan = importer.build_plan(ws, m, music.library())
    assert not plan.has_work and plan.already_imported == 2


def test_duplicates_left_alone_but_used(ready):
    ws, m, music = ready
    pid = music.existing("jóga", "BJÖRK", "Homogenic", 4.0)
    before = dict(music.tracks[pid])
    go(ready)
    assert music.tracks[pid] == before
    assert next(v for v in music.lists.values() if v[1] == "Smart")[3] == [pid]
    music.existing("Help!", "The Beatles", "Help!", 200)  # same names, different recording
    assert importer.build_plan(ws, m, music.library()).duplicates == 1


def test_interrupted_import_resumes(ready):
    ws, m, music = ready
    music.crash_after = 2
    with pytest.raises(TuneLiftError):
        go(ready)
    plan = importer.build_plan(ws, m, music.library())
    assert not plan.add and [t.title for t, _ in plan.finish] == ["Jóga"]
    go(ready)
    assert sorted(t["name"] for t in music.tracks.values()) == ["Help!", "Jóga"] and len(music.lists) == 3


@pytest.mark.parametrize("change", ["path", "count"])
def test_stops_if_library_changes_after_confirming(ready, change):
    _, _, music = ready

    def relaunch():
        music.running = True
        if change == "path":
            music.lib_path = music.lib_path.parent / "Another.musiclibrary"
        else:
            music.existing("Surprise", "", "")
    music.launch = relaunch
    with pytest.raises(TuneLiftError):
        go(ready)
    assert not music.writes


def test_warns_when_music_does_not_copy(phone, tmp_path):
    ws = Workspace(tmp_path / "ws")
    m = asyncio.run(pull(FolderSource(phone, "Test"), ws, FakeUI()))
    music = FakeMusic(tmp_path, copies=False)
    ui = FakeUI()
    go((ws, m, music), ui)
    assert any("never be deleted" in w for w in ui.warnings)


def test_undo_removes_only_ours(ready):
    ws, m, music = ready
    keep = music.existing("Other", "Someone", "Thing")
    s = go(ready)
    tracks, playlists, files = importer.undo(s, music, FakeUI())
    assert (tracks, playlists, files) == (2, 3, []) and not list(music.media.iterdir())
    assert list(music.tracks) == [keep] and not music.lists
    with pytest.raises(TuneLiftError):
        importer.undo(s, music, FakeUI())
    assert len(importer.build_plan(ws, m, music.library()).add) == 2
    music.lib_path = music.lib_path.parent / "Another.musiclibrary"
    assert len(importer.build_plan(ws, m, music.library()).add) == 2
    with pytest.raises(TuneLiftError):
        importer.undo(s, music, FakeUI())


def test_every_write_checks_which_library_is_open(tmp_path, monkeypatch):
    music = MusicApp()
    monkeypatch.setattr(music, "preferences", lambda: (tmp_path / "Real.musiclibrary", None))
    monkeypatch.setattr(music, "_run", lambda *a, **k: pytest.fail("touched the wrong library"))
    music.expected = tmp_path / "Test.musiclibrary"
    for write in (lambda: music.add("5", tmp_path, tmp_path), lambda: music.remove("5", tmp_path, "track", ["A"]),
                  lambda: music.add_playlist("5", tmp_path, "1", "playlist", "x", "", [])):
        with pytest.raises(TuneLiftError):
            write()


SCRIPTS = ["add", "inspect", "playlist", "quit", "remove", "snapshot"]


@pytest.mark.parametrize("name", SCRIPTS)
def test_scripts_match_musics_dictionary(name, tmp_path):
    path = resources.files("tunelift") / "scripts" / f"{name}.applescript"
    r = subprocess.run(["osacompile", "-o", str(tmp_path / "x.scpt"), str(path)], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr


def test_trash_reports_what_it_could_not_move(tmp_path):
    assert MusicApp().trash([str(tmp_path / "not there é.mp3")]) == [str(tmp_path / "not there é.mp3")]


def test_script_helpers(tmp_path):
    """Run the real journal, date and splitting code, without involving Music."""
    text = (resources.files("tunelift") / "scripts/add.applescript").read_text()
    main = '''
on run argv
  my logLine(item 1 of argv, {"added", "1", "Jóga" & linefeed & "x"})
  my logLine(item 1 of argv, {"done", "1", "P"})
  set d to my makeDate(item 2 of argv)
  set b to read (POSIX file (item 3 of argv)) as «class utf8»
  return ((year of d) as text) & "/" & ((month of d as integer) as text) & "/" & (day of d) & "/" & (time of d) & "/" & (count of my splitText(b, character id 31)) & "/" & (item 2 of my splitText(b, character id 31))
end run'''
    batch = tmp_path / "b"
    batch.write_text("a\x1fBjörk\nü\x1fc", encoding="utf-8")
    r = subprocess.run(["osascript", "-", str(tmp_path / "journal.log"), importer._date(1709210096), str(batch)],
                       input=text.split("on run argv")[0] + main, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    y, mo, d, secs = importer._date(1709210096).split("-")
    assert r.stdout.rstrip("\n") == f"{y}/{mo}/{d}/{secs}/3/Björk\nü"
    s = importer.Session(tmp_path)
    assert s.events() == [["added", "1", "Jóga x"], ["done", "1", "P"]]
