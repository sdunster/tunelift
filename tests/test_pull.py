import asyncio
import os

import pytest
from conftest import BIG, FakeUI

from tunelift import audio
from tunelift.device import AfcSource, FolderSource
from tunelift.library_db import APPLE_EPOCH, safe_device_path
from tunelift.models import Manifest
from tunelift.pull import DATABASE, Workspace, fetch, pull


def do_pull(phone, tmp_path, **kw):
    ws = Workspace(tmp_path / "ws")
    return ws, asyncio.run(pull(FolderSource(phone, "Test"), ws, FakeUI(), **kw))


def test_metadata_survives(phone, tmp_path):
    before = {p: p.read_bytes() for p in phone.rglob("*") if p.is_file()}
    ws, m = do_pull(phone, tmp_path)
    assert {p: p.read_bytes() for p in phone.rglob("*") if p.is_file()} == before
    t = next(t for t in m.tracks if t.id == str(BIG))
    assert (t.title, t.artist, t.album, t.sort_artist, t.year, t.track_number) == ("Jóga", "Björk", "Homogenic", "Bjork", 1997, 2)
    assert (t.rating, t.favorited, t.play_count, t.skip_count) == (80, True, 42, 3)
    assert t.played_at == 700000300 + APPLE_EPOCH and t.skipped_at is None
    assert t.lyrics == "line one\nline two" and t.status == "ready"
    assert next(t for t in m.tracks if t.title == "Help!").rating == 0  # derived, not chosen by the owner
    assert Manifest.load(ws.manifest) == m


def test_statuses(phone, tmp_path):
    _, m = do_pull(phone, tmp_path)
    assert {t.title: t.status for t in m.tracks} == {
        "Jóga": "ready", "Help!": "ready", "Locked": "drm", "Older": "drm", "Gone": "missing"}
    assert m.cloud_only == 2 and m.not_music == 1  # Cloud, and Evil whose path escapes the media folder
    assert m.unlisted == ["iTunes_Control/Music/F01/ZZZZ.mp3"]


def test_playlists(phone, tmp_path):
    _, m = do_pull(phone, tmp_path)
    p = {p.name: p for p in m.playlists}
    assert set(p) == {"Mix", "Folder", "Smart", "All locked"}
    assert p["Mix"].track_ids == [str(BIG), "-5", "-5", "3"] and p["Mix"].parent_id == "102"
    assert p["Folder"].is_folder and p["Smart"].is_smart


def test_artwork_added_to_a_copy_only(phone, tmp_path):
    ws, m = do_pull(phone, tmp_path)
    t = next(t for t in m.tracks if t.title == "Jóga")
    assert t.local_path.startswith("prepared/") and audio.has_artwork(ws.root / t.local_path)
    assert (ws.files / t.device_path).read_bytes() == (phone / t.device_path).read_bytes()


def test_resume_and_bad_copy(phone, tmp_path):
    ws, _ = do_pull(phone, tmp_path)
    src, remote = FolderSource(phone), "iTunes_Control/Music/F00/AAAA.m4a"
    assert asyncio.run(fetch(src, remote, ws.files / remote)) is False
    (ws.files / remote).write_bytes(b"short")
    assert asyncio.run(fetch(src, remote, ws.files / remote)) is True

    class Short(FolderSource):
        async def read(self, path):
            yield b"x"
    with pytest.raises(OSError):
        asyncio.run(fetch(Short(phone), remote, tmp_path / "out.m4a"))
    assert not (tmp_path / "out.m4a").exists() and not (tmp_path / "out.m4a.part").exists()


@pytest.mark.parametrize("content", [None, b"this is not a database at all" * 100])
def test_falls_back_to_tags(phone, tmp_path, content):
    os.remove(phone / (DATABASE + "-wal"))
    if content is None:
        os.remove(phone / DATABASE)
    else:
        (phone / DATABASE).write_bytes(content)
    _, m = do_pull(phone, tmp_path)
    assert m.notes and not m.playlists
    assert {(t.title, t.artist) for t in m.tracks if t.status == "ready"} >= {("Tagged", "Tagger")}


def test_unlisted_on_request(phone, tmp_path):
    _, m = do_pull(phone, tmp_path, include_unlisted=True)
    assert next(t for t in m.tracks if "ZZZZ" in t.device_path).title == "Tagged"


def test_paths():
    assert safe_device_path("iTunes_Control/Music/F00", "A.m4a") == "iTunes_Control/Music/F00/A.m4a"
    assert safe_device_path("a", "../../b") is None
    assert safe_device_path("/a", "/b") == "b"


def test_phone_client_cannot_write():
    public = {n for n in dir(AfcSource) if not n.startswith("_")}
    assert public == {"stat", "listdir", "read"}
