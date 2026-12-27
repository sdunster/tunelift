"""Space checks, deleting copies that are no longer needed, and copying one song at a time."""

import asyncio
import shutil
from collections import namedtuple
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from conftest import BIG, FakeMusic, FakeUI

from tunelift import cli, importer
from tunelift import pull as pulling
from tunelift.device import FolderSource
from tunelift.models import TuneLiftError
from tunelift.pull import Workspace, check_space, list_songs, pull


def copies(ws):
    return [p for d in (ws.files, ws.prepared) if d.exists() for p in d.rglob("*") if p.is_file()]


def pulled(phone, tmp_path, **kw):
    ws = Workspace(tmp_path / "ws")
    m = asyncio.run(pull(FolderSource(phone, "Test"), ws, FakeUI()))
    music = FakeMusic(tmp_path, **kw)
    return ws, m, music


def do_import(ws, m, music):
    return importer.run_import(ws, m, importer.build_plan(ws, m, music.library()), music, FakeUI())


def transfer(phone, ws, music, ui=None, source=FolderSource):
    @asynccontextmanager
    async def connect():
        assert music.running  # only once Music has reopened
        yield source(phone, "Test")

    async def go():
        m = await list_songs(FolderSource(phone, "Test"), ws, FakeUI())
        assert not copies(ws)
        plan = importer.build_plan(ws, m, music.library(), from_phone=True)
        return m, await importer.run_import_from_phone(ws, m, plan, music, ui or FakeUI(), connect)
    return asyncio.run(go())


# Space checks

@pytest.fixture
def disk(monkeypatch):
    def set_free(gb):
        usage = namedtuple("usage", "total used free")(10**13, 0, int(gb * 1e9) + pulling.SPARE_BYTES)
        monkeypatch.setattr(pulling.shutil, "disk_usage", lambda p: usage)
    return set_free


def test_first_check_counts_the_later_copies(phone, tmp_path, disk):
    ws = Workspace(tmp_path / "ws")
    m = asyncio.run(list_songs(FolderSource(phone, "Test"), ws, FakeUI()))
    song = next(t for t in m.tracks if t.id == str(BIG))
    song.size = 10**10
    assert song.artwork_device_path

    def check(gb, **kw):
        disk(gb)
        check_space(ws, [song], tmp_path, kw.pop("imported", set()), **kw)

    check(30.1)  # the song, a copy with artwork, and Music's own
    with pytest.raises(TuneLiftError) as e:
        check(29.9)
    assert e.value.code == "space"
    check(20.1, imported={song.id})
    check(10.1, songs_only=True)
    with pytest.raises(TuneLiftError) as e:
        check(9.9, songs_only=True)
    assert e.value.code == "space-songs"


# Deleting copies

def test_clean_deletes_only_what_music_has(phone, tmp_path):
    ws, m, music = pulled(phone, tmp_path)
    assert not importer.spare_copies(ws, m, music).songs  # nothing imported yet
    s = do_import(ws, m, music)
    before = {p.read_bytes() for p in music.media.iterdir()}
    c = importer.clean_up(ws, m, music)
    assert {t.title for t in c.songs} == {"Jóga", "Help!"} and c.bytes > 0
    assert [p.name for p in copies(ws)] == ["CCCC.m4a"] and c.kept == 1  # never imported
    assert {p.read_bytes() for p in music.media.iterdir()} == before
    assert not importer.build_plan(ws, m, music.library()).has_work
    assert importer.undo(s, music, FakeUI())[0] == 2  # still works without them


@pytest.mark.parametrize("harm", ["missing", "truncated", "not audio", "same file", "deleted in Music"])
def test_clean_keeps_what_music_may_not_have(phone, tmp_path, harm):
    ws, m, music = pulled(phone, tmp_path)
    s = do_import(ws, m, music)
    pid = s.state()["added"][str(BIG)]
    theirs = Path(music.tracks[pid]["loc"])
    size = theirs.stat().st_size
    ours = ws.root / next(t for t in m.tracks if t.id == str(BIG)).local_path
    if harm == "missing":
        theirs.unlink()
    elif harm == "truncated":
        theirs.write_bytes(theirs.read_bytes()[: size // 2])
    elif harm == "not audio":
        theirs.write_bytes(b"x" * size)
    elif harm == "same file":
        theirs.unlink()
        theirs.hardlink_to(ours)
    else:
        del music.tracks[pid]
    assert [t.title for t in importer.clean_up(ws, m, music).songs] == ["Help!"]
    assert ours.exists()


def test_clean_keeps_everything_when_music_does_not_copy(phone, tmp_path):
    ws, m, music = pulled(phone, tmp_path, copies=False)
    do_import(ws, m, music)
    before = copies(ws)
    assert not importer.clean_up(ws, m, music).songs and copies(ws) == before


def test_clean_keeps_songs_another_library_may_play(phone, tmp_path):
    ws, m, music = pulled(phone, tmp_path, copies=False)
    do_import(ws, m, music)
    other = tmp_path / "other"
    other.mkdir()
    second = FakeMusic(other)
    do_import(ws, m, second)
    before = copies(ws)
    assert not importer.clean_up(ws, m, second).songs and copies(ws) == before


# One song at a time

def test_transfer_matches_a_normal_import(phone, tmp_path):
    ws, music = Workspace(tmp_path / "ws"), FakeMusic(tmp_path)
    most, add = [], music.add

    def watched(*a):
        most.append(len({p.name for p in copies(ws)}))
        add(*a)
    music.add = watched
    ui = FakeUI()
    m, s = transfer(phone, ws, music, ui)
    assert most == [1, 1] and not copies(ws)  # never more than one song here
    r = importer.verify(m, s, music)
    assert (r.added, r.failed, r.different, r.without_file, r.playlists) == (2, [], [], 0, 3)
    pid = {t["name"]: p for p, t in music.tracks.items()}
    assert {v[1]: v[3] for v in music.lists.values()} == {
        "Folder": [], "Mix": [pid["Jóga"], pid["Help!"], pid["Help!"]], "Smart": [pid["Jóga"]]}  # and not "All locked"
    assert ui.warnings == ["Björk - Locked: protected by FairPlay"]
    m = asyncio.run(list_songs(FolderSource(phone, "Test"), ws, FakeUI()))
    again = importer.build_plan(ws, m, music.library(), from_phone=True)
    assert again.already_imported == 2 and not again.playlists


def test_transfer_stops_if_music_does_not_copy(phone, tmp_path):
    ws, music = Workspace(tmp_path / "ws"), FakeMusic(tmp_path, copies=False)
    with pytest.raises(TuneLiftError) as e:
        transfer(phone, ws, music)
    assert e.value.code == "copying" and not music.tracks and len(music.writes) == 1
    music.copies = True  # turned on, as asked
    transfer(phone, ws, music)
    assert len(music.tracks) == 2 and not copies(ws)


def test_transfer_resumes_after_the_phone_goes(phone, tmp_path):
    ws, music = Workspace(tmp_path / "ws"), FakeMusic(tmp_path)

    class Unplugged(FolderSource):
        async def read(self, path):
            if "AAAA" in path:
                raise ConnectionError
            async for c in super().read(path):
                yield c
    with pytest.raises(ConnectionError):
        transfer(phone, ws, music, source=Unplugged)
    assert [t["name"] for t in music.tracks.values()] == ["Help!"] and not copies(ws)
    transfer(phone, ws, music)
    assert sorted(t["name"] for t in music.tracks.values()) == ["Help!", "Jóga"] and not copies(ws)


def test_transfer_interrupted_between_adding_and_finishing(phone, tmp_path):
    ws, music = Workspace(tmp_path / "ws"), FakeMusic(tmp_path)
    music.crash_after = 2
    with pytest.raises(TuneLiftError):
        transfer(phone, ws, music)
    assert copies(ws)
    shutil.copytree(ws.files, tmp_path / "keep")

    m = asyncio.run(list_songs(FolderSource(phone, "Test"), ws, FakeUI()))
    plan = importer.build_plan(ws, m, music.library(), from_phone=True)
    assert [t.title for t, _ in plan.finish] == ["Jóga"]

    @asynccontextmanager
    async def connect():
        yield FolderSource(phone, "Test")
    asyncio.run(importer.run_import_from_phone(ws, m, plan, music, FakeUI(), connect))
    assert len(music.tracks) == 2 and not copies(ws)


def test_transfer_without_a_database_spots_duplicates_by_tag(phone, tmp_path):
    for p in (phone / "iTunes_Control/iTunes").glob("MediaLibrary*"):
        p.unlink()
    ws, music = Workspace(tmp_path / "ws"), FakeMusic(tmp_path)
    music.existing("Tagged", "Tagger", "")
    transfer(phone, ws, music)
    assert [t["name"] for t in music.tracks.values() if t.get("name") == "Tagged"] == ["Tagged"] and not copies(ws)


def test_commands(phone, tmp_path, monkeypatch, capsys):
    music = FakeMusic(tmp_path)
    monkeypatch.setattr(cli, "MusicApp", lambda: music)
    ws, src = ["--workspace", str(tmp_path / "ws")], ["--from-folder", str(phone)]
    assert cli.main(["transfer", "-n", *src, *ws]) == 0 and not music.writes
    assert cli.main(["transfer", *src, *ws]) == 0 and len(music.tracks) == 2
    assert "2 new songs" in capsys.readouterr().out and not copies(Workspace(tmp_path / "ws"))
    assert cli.main(["undo", *ws]) == 0 and not music.tracks
    assert cli.main(["pull", *src, *ws]) == 0 and cli.main(["import", *ws]) == 0
    assert "tunelift clean" in capsys.readouterr().out
    before = copies(Workspace(tmp_path / "ws"))
    assert cli.main(["clean", "-n", *ws]) == 0 and copies(Workspace(tmp_path / "ws")) == before
    assert cli.main(["clean", *ws]) == 0 and len(copies(Workspace(tmp_path / "ws"))) == 1


def test_app_flow(phone, tmp_path, monkeypatch, capsys):
    from test_api import run

    from tunelift import api
    music, ws = FakeMusic(tmp_path), tmp_path / "TuneLift/Phone"
    monkeypatch.setattr(api, "MusicApp", lambda: music)
    out = run(capsys, "pull", "--list-only", "--from-folder", phone, "--workspace", ws)[1]
    assert out[-1]["ready"] == 3 and not copies(Workspace(ws))  # one is only found to be protected once copied
    target = ("--workspace", ws, "--library", music.lib_path)
    assert run(capsys, "plan", "--from-phone", *target)[1][-1]["add"] == 3
    out = run(capsys, "import", "--from-phone", "--from-folder", phone, *target)[1]
    assert (out[-1]["added"], out[-1]["spare_bytes"]) == (2, 0) and not copies(Workspace(ws))
    run(capsys, "pull", "--from-folder", phone, "--workspace", ws)
    assert run(capsys, "clean", "--workspace", ws, "--library", tmp_path / "Other.musiclibrary")[0] == 1
    assert run(capsys, "clean", *target)[1][-1]["bytes"] > 0
